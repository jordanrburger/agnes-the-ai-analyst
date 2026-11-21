from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_INDICATORS = 100


class MonitoringRefused(Exception):
    def __init__(self, code: str, message: str | None = None, status: int = 403):
        self.code = code
        self.message = message or code.replace("_", " ")
        self.status = status
        super().__init__(self.message)


class IndicatorAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    indicator_id: str = Field(min_length=1, max_length=200)
    status: Literal["attention", "okay", "unknown"]
    headline: str = Field(min_length=1, max_length=240)
    explanation: str = Field(min_length=1, max_length=6000)
    severity: Literal["info", "warning", "critical"] = "warning"
    material_change: bool = False
    material_change_reason: str = Field(default="", max_length=2000)
    evidence: list[str] = Field(default_factory=list, max_length=50)


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=4000)
    assessments: list[IndicatorAssessment] = Field(min_length=1, max_length=MAX_INDICATORS)


def validated_assessment(answer: str, observations: list[dict[str, Any]], evidence: list[dict]) -> dict:
    import json

    text = answer.strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1])
    if len(text) > 200_000:
        raise MonitoringRefused("assessment_too_large", status=422)
    parsed = Assessment.model_validate(json.loads(text))
    known = {row["indicator_id"]: row for row in observations}
    refs = {row["id"] for row in evidence}
    returned = [row.indicator_id for row in parsed.assessments]
    if len(returned) != len(set(returned)) or set(returned) != set(known):
        raise MonitoringRefused("assessment_indicator_mismatch", status=422)
    for row in parsed.assessments:
        if not set(row.evidence) <= refs:
            raise MonitoringRefused("assessment_evidence_mismatch", status=422)
        if row.material_change and not row.material_change_reason.strip():
            raise MonitoringRefused("assessment_change_reason_missing", status=422)
        if known[row.indicator_id].get("status") != "ready" and row.status != "unknown":
            raise MonitoringRefused("assessment_unavailable_source", status=422)
        if row.status != "unknown" and not row.evidence:
            raise MonitoringRefused("assessment_evidence_missing", status=422)
    return parsed.model_dump()
