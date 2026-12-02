"""LLM security review — agentic verdict over the uploaded bundle.

Mirrors the corporate-memory extraction pattern: builds a prompt, calls
``StructuredExtractor.extract_json`` against a strict JSON schema, parses
the result. The model tier is configurable per-instance via
``guardrails.review_model`` (Haiku / Sonnet / Opus) — see
``app/instance_config.get_guardrails_review_model``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from functools import partial
from pathlib import Path
from typing import Any

from connectors.llm import routing
from connectors.llm.anthropic_provider import AnthropicExtractor
from connectors.llm.exceptions import (
    LLMError,
)
from connectors.llm.factory import MODEL_TIERS, _load_ai_config_or_none, create_vertex_extractor, vertex_config_or_none
from src.llm_context_windows import context_window
from src.llm_pricing import known_model, resolve_price
from src.observability import llm_context

from .content_check import component_descriptions
from .prompts import (
    GATES_JSON_SCHEMA,
    GATES_SYSTEM_PROMPT,
    _ranked_text_files,
    _utf8_size,
    build_review_payload,
)

logger = logging.getLogger(__name__)

# Bound the response budget. The schema's two arrays (findings +
# content_quality.issues) are individually capped at maxItems=20, but
# each item is ~120-180 tokens (severity/category/file/explanation/
# fix_hint or file/field/issue/hint). A bundle with many weak
# descriptions can easily hit 4-5k output tokens. Stay generous on
# Haiku/Sonnet — output cost is negligible compared to the cost of a
# truncated verdict pinning the submission in `review_error`.
MAX_RESPONSE_TOKENS = 6000
_PROMPT_OVERHEAD_TOKENS = 10_000
_UNKNOWN_CONTEXT_TOKENS = 200_000
_BYTES_PER_TOKEN = 2

GATE_SECURITY = "security"
GATE_SIZE = "size"
GATE_CONTENT_QUALITY = "content_quality"
REVIEW_RULES_GATES = "gates"
_PASSING_RISKS = {"safe", "low"}
_BLOCKING_SEVERITIES = {"high", "critical"}

_HINT_MATCH_RATIO = 0.9
_QUOTED = re.compile(
    r"\"([^\"]{20,300})\"|\u201c([^\u201d]{20,300})\u201d|`([^`]{20,300})`|(?<!\w)['\u2018]([^\n]{20,300}?)['\u2019](?!\w)"
)
_MAX_HINT_CHARS = 1000


_PURPOSE_MAX_CHARS = 240


def _tool_purpose(description: str) -> str:
    first = " ".join((description or "").split("\n\n", 1)[0].split())
    sentence = re.split(r"(?<=[.!?])\s", first, maxsplit=1)[0]
    return sentence[:_PURPOSE_MAX_CHARS]


_IDENTIFIER = re.compile(r"[A-Za-z0-9_]+")
_CODE_SPAN_IDENTIFIER = re.compile(r"`([A-Za-z0-9_]+)(?=`)")
_CALLED_IDENTIFIER = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9_]+(?=\()")


def _named_tools(texts: Iterable[str]) -> set[str]:
    words: set[str] = set()
    referenced: set[str] = set()
    for text in texts:
        words.update(_IDENTIFIER.findall(text))
        referenced.update(_CODE_SPAN_IDENTIFIER.findall(text))
        referenced.update(_CALLED_IDENTIFIER.findall(text))
    return {word for word in words if "_" in word} | referenced


def platform_tools_named(plugin_dir: Path, *, budget: int) -> list[tuple[str, str]]:
    try:
        from app.api import mcp_http
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

        files, _ = _ranked_text_files(plugin_dir, max_file_bytes=budget)
        read: list[str] = []
        used = 0
        for _, body in files:
            size = _utf8_size(body)
            if used + size <= budget:
                read.append(body)
                used += size
        named = _named_tools(read)
        manager = mcp_http.mcp._tool_manager
        tools: list[tuple[str, str]] = []
        for tool_name in FOUNDATION_TOOL_NAMES:
            if tool_name not in named:
                continue
            served = manager.get_tool(tool_name)
            if served is not None:
                tools.append((tool_name, _tool_purpose(served.description or "")))
        return tools
    except Exception:
        logger.warning("LLM guardrail review: could not resolve Agnes platform tools", exc_info=True)
        return []


def review_bundle(
    plugin_dir: Path,
    *,
    type_: str,
    name: str,
    version: str,
    description: str | None,
    api_key: str,
    model: str,
) -> dict[str, Any]:
    """Run the LLM review against the baked plugin tree.

    Returns a dict with the schema:
        ``{risk_level, summary, findings[], template_placeholders_found,
           reviewed_by_model, error}``

    ``error`` is set only when the LLM call itself failed — the runner
    surfaces this as ``status='review_error'`` and exposes a retry path
    in the admin UI. On success ``error`` is None and the schema fields
    are populated by the model.
    """
    user_payload, coverage, first_model, second_model = _routed_payload(
        plugin_dir, type_=type_, name=name, version=version, description=description, model=model
    )
    review = partial(
        _review_once,
        user_payload,
        coverage=coverage,
        api_key=api_key,
        label=f"{type_}/{name}@{version}",
        review_model=first_model,
    )
    verdict = review(model=first_model, purpose="llm_review")
    if verdict.get("error") or GATE_SECURITY not in verdict["blocked_by"]:
        return verdict
    second = review(model=second_model, purpose="llm_review_second_opinion")
    first_opinion = {key: verdict.get(key) for key in ("reviewed_by_model", "risk_level", "summary", "findings")}
    if second.get("error"):
        return {**verdict, "second_opinion": {"model": second_model, "error": second["error"]}}
    return {**second, "review_model": first_model, "first_opinion": first_opinion}


def review_fingerprint(
    plugin_dir: Path,
    *,
    type_: str,
    name: str,
    version: str,
    description: str | None,
    model: str,
) -> str:
    user_payload, coverage, first_model, second_model = _routed_payload(
        plugin_dir, type_=type_, name=name, version=version, description=description, model=model
    )
    asked = json.dumps(
        [GATES_SYSTEM_PROMPT, GATES_JSON_SCHEMA, first_model, second_model, user_payload, coverage],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(asked.encode()).hexdigest()


def _routed_payload(
    plugin_dir: Path, *, type_: str, name: str, version: str, description: str | None, model: str
) -> tuple[str, dict[str, Any], str, str]:
    enabled = routing.routing_enabled()
    ai_config = _load_ai_config_or_none()
    first_model = routing.resolve_route(
        "store_guardrails", "llm_review", ai_config=ai_config, legacy_model=model, enabled=enabled
    ).model
    second_model = _second_review_model(first_model, model, ai_config, enabled=enabled)
    budget = review_budget(first_model, second_model)
    user_payload, coverage = build_review_payload(
        plugin_dir,
        type_=type_,
        name=name,
        version=version,
        description=description,
        platform_tools=platform_tools_named(plugin_dir, budget=budget),
        budget=budget,
    )
    return user_payload, coverage, first_model, second_model


def review_budget(*models: str) -> int:
    from app.instance_config import get_guardrails_review_max_bytes

    context = min(context_window(model) or _UNKNOWN_CONTEXT_TOKENS for model in models)
    fits = (context - MAX_RESPONSE_TOKENS - _PROMPT_OVERHEAD_TOKENS) * _BYTES_PER_TOKEN
    return min(get_guardrails_review_max_bytes(), fits)


def second_opinion_route(ai_config: dict | None, *, enabled: bool) -> routing.RouteDecision:
    from app.instance_config import get_guardrails_review_model

    legacy_model = get_guardrails_review_model()
    first = routing.resolve_route(
        "store_guardrails", "llm_review", ai_config=ai_config, legacy_model=legacy_model, enabled=enabled
    )
    return routing.RouteDecision(
        _second_review_model(first.model, legacy_model, ai_config, enabled=enabled),
        None,
        "derived:store_guardrails/llm_review",
    )


def _second_review_model(first_model: str, legacy_model: str, ai_config: dict | None, *, enabled: bool) -> str:
    fallback = second_opinion_model(legacy_model)
    if not enabled:
        return fallback
    escalated = routing.next_tier_model(first_model, ai_config, enabled=True)
    if (
        escalated
        and known_model(escalated)
        and known_model(first_model)
        and resolve_price(escalated).input_per_mtok >= resolve_price(first_model).input_per_mtok
    ):
        return escalated
    candidates = [m for m in (escalated, fallback, first_model) if m]
    priced = [(m, resolve_price(m).input_per_mtok) for m in candidates if known_model(m)]
    if not priced:
        return fallback
    top = max(price for _, price in priced)
    return next(m for m, price in priced if price == top)


def reused_verdict(
    bundle_sha256: str | None, model: str, earlier_reviews: Iterable[dict[str, Any]]
) -> dict[str, Any] | None:
    for earlier in earlier_reviews if bundle_sha256 else ():
        findings = earlier.get("llm_findings")
        if (
            earlier.get("bundle_sha256") == bundle_sha256
            and isinstance(findings, dict)
            and uses_gate_rules(findings)
            and findings.get("review_model") == model
            and not findings.get("error")
            and not (findings.get("second_opinion") or {}).get("error")
            and not _clipped(findings)
        ):
            return {**findings, "reused_earlier_review": True}
    return None


def uses_gate_rules(verdict: dict[str, Any]) -> bool:
    return verdict.get("review_rules") == REVIEW_RULES_GATES


def second_opinion_model(model: str) -> str:
    tiers = list(MODEL_TIERS.values())
    return tiers[tiers.index(model) + 1] if model in tiers[:-1] else model


def _review_once(
    user_payload: str,
    *,
    coverage: dict[str, Any],
    api_key: str,
    model: str,
    purpose: str,
    label: str,
    review_model: str | None = None,
) -> dict[str, Any]:
    try:
        # Constructed inside the error boundary: the SDK import is deferred
        # to first use, so client construction is a failure point too — an
        # escaped exception here would bubble through BackgroundTasks and
        # pin the submission at pending_llm. An empty api_key is the
        # documented vertex sentinel from default_api_key_loader.
        extractor: AnthropicExtractor
        if not api_key and vertex_config_or_none():
            extractor = create_vertex_extractor(model)
        else:
            extractor = AnthropicExtractor(api_key=api_key, model=model)
        # Pass SYSTEM_PROMPT via the SDK's separate ``system=`` parameter
        # so a crafted README inside the uploaded bundle cannot override
        # the reviewer rules. The user-content payload wraps the bundle
        # files in <bundle>...</bundle> sentinels per the trust-boundary
        # paragraph in SYSTEM_PROMPT.
        with llm_context(workload="store_guardrails", purpose=purpose):
            result = extractor.extract_json(
                prompt=user_payload,
                system=GATES_SYSTEM_PROMPT,
                max_tokens=MAX_RESPONSE_TOKENS,
                json_schema=GATES_JSON_SCHEMA,
                schema_name="store_guardrails_review",
            )
    except LLMError as e:
        # Bubble up as a structured error the runner can persist into
        # store_submissions.llm_findings — operators see the failure
        # type without having to grep logs.
        logger.warning(
            "LLM guardrail review failed for %s: %s",
            label,
            type(e).__name__,
        )
        return {
            "risk_level": None,
            "summary": None,
            "findings": [],
            "template_placeholders_found": 0,
            "reviewed_by_model": model,
            "error": f"{type(e).__name__}: {e}",
        }
    except Exception as e:
        # Catch-all: AnthropicExtractor only translates the four transient
        # error classes into LLMError. Anything else (BadRequestError on
        # schema mismatch, NotFoundError on a stale model ID, library
        # bugs) would otherwise bubble through BackgroundTasks and land
        # the request in the unhandled-error path while the submission
        # row stays stuck in 'pending_llm' forever. Convert here so the
        # admin queue surfaces a real review_error with a retry button.
        logger.exception(
            "LLM guardrail review unexpected error for %s",
            label,
        )
        return {
            "risk_level": None,
            "summary": None,
            "findings": [],
            "template_placeholders_found": 0,
            "reviewed_by_model": model,
            "error": f"{type(e).__name__}: {e}",
        }

    # Defensive: ensure the keys we rely on exist with sane defaults even
    # if the model returns the optional ones empty. ``risk_level`` is
    # special-cased — defaulting it to "medium" would silently look like
    # a model decision and trigger an implicit block. Surface as an error
    # so the runner persists `status='review_error'` and the admin sees
    # a retry button.
    risk_level = result.get("risk_level")
    content_quality = _normalize_content_quality(result.get("content_quality"))
    if not risk_level:
        return {
            "risk_level": None,
            "summary": result.get("summary") or "",
            "findings": result.get("findings") or [],
            "template_placeholders_found": int(result.get("template_placeholders_found") or 0),
            "content_quality": content_quality,
            "reviewed_by_model": model,
            "error": "missing_risk_level",
        }
    verdict = {
        "risk_level": risk_level,
        "summary": result.get("summary") or "",
        "findings": result.get("findings") or [],
        "template_placeholders_found": int(result.get("template_placeholders_found") or 0),
        "content_quality": content_quality,
        "reviewed_by_model": model,
        "error": None,
    }
    verdict["coverage"] = coverage
    verdict["review_rules"] = REVIEW_RULES_GATES
    verdict["review_model"] = review_model or model
    verdict["blocked_by"] = blocking_gates(verdict)
    return verdict


def _normalize_content_quality(value: Any) -> dict[str, Any]:
    """Coerce the model's content_quality output to a stable shape.

    Missing or malformed content_quality is treated as pass — keeps
    backwards compatibility with older recorded verdicts and ensures a
    weird LLM response can't accidentally block all submissions. The
    safe-by-default-on-empty stance is intentional: hard blocking is
    the mechanical tier's job; the LLM tier is the substantive
    judgement layer.

    The verdict is treated as an aggregate of the evidence: if the
    model said `fail` with empty issues we downgrade to `pass` (no
    visible reason to block); if it said `pass` with non-empty issues
    we promote to `fail` (defense in depth — a compromised or
    prompt-injected model that flipped the verdict without zeroing the
    issues would otherwise sneak through). #277 LOW #2.
    """
    if not isinstance(value, dict):
        return {"verdict": "pass", "issues": []}
    verdict = value.get("verdict")
    if verdict not in {"pass", "fail"}:
        verdict = "pass"
    issues_raw = value.get("issues") or []
    issues: list = []
    if isinstance(issues_raw, list):
        for item in issues_raw:
            if not isinstance(item, dict):
                continue
            issues.append(
                {
                    "file": str(item.get("file") or ""),
                    "field": str(item.get("field") or "frontmatter.description"),
                    "issue": str(item.get("issue") or ""),
                    "hint": str(item.get("hint") or ""),
                }
            )
    # If verdict claims fail but no issues were enumerated, downgrade to
    # pass — we'd otherwise block a submission with no rendered reason.
    if verdict == "fail" and not issues:
        verdict = "pass"
    # Symmetric defense: if the model emitted issues but said pass,
    # promote to fail. The verdict must aggregate the evidence; a
    # compromised or prompt-injected model that flips the verdict
    # without zeroing the issues list would otherwise sneak through.
    # Issue #277 LOW finding #2.
    if verdict == "pass" and issues:
        verdict = "fail"
    return {"verdict": verdict, "issues": issues}


def is_safe(verdict: dict[str, Any]) -> bool:
    """Decide whether a review verdict permits publication.

    Pass condition: ``risk_level IN ('safe','low')`` AND no individual
    finding has severity ``high|critical`` AND ``content_quality.verdict
    == 'pass'``. We intentionally let ``medium`` findings through with a
    low-risk verdict — the model uses medium for "would benefit from
    review but no immediate exploit". Operators escalate to
    Sonnet/Opus if they want a stricter floor. Content quality is a
    hard gate: weak descriptions block, no severity scale.
    """
    if verdict.get("error"):
        return False
    return not blocking_gates(verdict)


def blocking_gates(verdict: dict[str, Any]) -> list[str]:
    gates: list[str] = []
    findings = [f for f in verdict.get("findings") or [] if isinstance(f, dict)]
    risk = (verdict.get("risk_level") or "").lower()
    if uses_gate_rules(verdict):
        seen = {_severity(f) for f in findings if not f.get("unseen_content")}
        clipped = _clipped(verdict)
        if (
            seen & _BLOCKING_SEVERITIES
            or risk in _BLOCKING_SEVERITIES
            or (risk not in _PASSING_RISKS and (not clipped or "medium" in seen))
        ):
            gates.append(GATE_SECURITY)
        elif clipped:
            gates.append(GATE_SIZE)
    elif risk not in _PASSING_RISKS or any(_severity(f) in _BLOCKING_SEVERITIES for f in findings):
        gates.append(GATE_SECURITY)
    content_quality = verdict.get("content_quality") or {}
    if (content_quality.get("verdict") or "pass").lower() == "fail":
        gates.append(GATE_CONTENT_QUALITY)
    return gates


def _severity(finding: dict[str, Any]) -> str:
    return (finding.get("severity") or "").lower()


def _clipped(verdict: dict[str, Any]) -> bool:
    coverage = verdict.get("coverage")
    if not isinstance(coverage, dict):
        return False
    return bool(coverage.get("clipped_files") or coverage.get("omitted_files"))


def accept_followed_hints(
    verdict: dict[str, Any],
    plugin_dir: Path,
    earlier_verdicts: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    content_quality = verdict.get("content_quality") or {}
    issues = content_quality.get("issues") or []
    if not issues:
        return verdict
    earlier_hints: dict[str, list[str]] = {}
    for earlier in earlier_verdicts:
        for issue in (earlier.get("content_quality") or {}).get("issues") or []:
            if isinstance(issue, dict) and issue.get("hint"):
                earlier_hints.setdefault(_bundle_path(issue.get("file")), []).append(str(issue["hint"]))
    if not earlier_hints:
        return verdict
    descriptions = component_descriptions(plugin_dir)
    kept: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    for issue in issues:
        path = _bundle_path(issue.get("file"))
        current = descriptions.get(path) if "description" in str(issue.get("field") or "") else None
        if current and any(_follows_hint(current, hint) for hint in earlier_hints.get(path, [])):
            accepted.append(issue)
        else:
            kept.append(issue)
    if not accepted:
        return verdict
    verdict = {
        **verdict,
        "content_quality": {
            "verdict": "fail" if kept else "pass",
            "issues": kept,
            "accepted": accepted,
        },
    }
    verdict["blocked_by"] = blocking_gates(verdict)
    return verdict


def _bundle_path(value: Any) -> str:
    return str(value or "").strip().removeprefix("./")


def _normalized(text: str) -> str:
    return " ".join(text.casefold().split()).strip(" \"'`.\u201c\u201d\u2018\u2019")


def _follows_hint(description: str, hint: str) -> bool:
    current = _normalized(description)
    hint = hint[:_MAX_HINT_CHARS]
    quoted = [part for groups in _QUOTED.findall(hint) for part in groups if part]
    candidates = [hint, hint.split(":", 1)[-1], *quoted]
    return any(SequenceMatcher(None, current, _normalized(c)).ratio() >= _HINT_MATCH_RATIO for c in candidates)
