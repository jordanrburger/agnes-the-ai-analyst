from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationInfo, field_validator

logger = logging.getLogger(__name__)

SCHEMA_V1 = "quality-report/v1"
MAX_DOCUMENT_BYTES = 256 * 1024

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def _clean(value: Any, limit: int) -> Any:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return value
    text = _CONTROL.sub("", unicodedata.normalize("NFC", value)).strip()
    return text[:limit]


def _https_or_none(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if len(url) > 2000 or any(ch.isspace() for ch in url):
        return None
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        return None
    return url


def _text(limit: int):
    return BeforeValidator(lambda v: _clean(v, limit))


Short = Annotated[str, _text(120)]
Medium = Annotated[str, _text(600)]
Link = Annotated[str | None, BeforeValidator(_https_or_none)]
Tone = Literal["good", "ok", "warn", "bad", "neutral"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class QualitySource(_Model):
    name: Short
    url: Link = None


class QualityScore(_Model):
    value: float
    max: float = Field(gt=0)


class QualityGrade(_Model):
    label: Short
    tone: Tone = "neutral"


class QualityNotice(_Model):
    severity: Literal["info", "warning", "critical"] = "info"
    label: Short
    text: Medium | None = None
    link: Link = None


class QualityItem(_Model):
    label: Short
    value: float | None = None
    max: float | None = Field(default=None, gt=0)
    weight: float | None = None
    tag: Short | None = None
    measured: bool = True


class QualityComponent(_Model):
    label: Short
    share: float | None = None
    value: float | None = None
    max: float | None = Field(default=None, gt=0)
    note: Short | None = None
    items: list[QualityItem] = Field(default_factory=list, max_length=40)

    @field_validator("share")
    @classmethod
    def _share_is_a_percentage(cls, value: float | None, info: ValidationInfo) -> float | None:
        if value is not None and (info.context or {}).get("ingest") and not 0 <= value <= 100:
            raise ValueError("share is a percentage from 0 to 100")
        return value


class QualityRecommendation(_Model):
    text: Medium
    impact: Short | None = None
    where: Short | None = None
    link: Link = None
    tables: list[Short] = Field(default_factory=list, max_length=50)


class QualityTable(_Model):
    table_id: str = Field(max_length=1000)
    score: QualityScore | None = None
    grade: QualityGrade | None = None
    provisional: bool = False


class QualityFact(_Model):
    label: Short
    value: Short


class QualityFinding(_Model):
    text: Medium
    link: Link = None


class QualityReport(_Model):
    schema_: Literal["quality-report/v1"] = Field(alias="schema")
    source: QualitySource
    score: QualityScore | None = None
    grade: QualityGrade
    provisional: bool = False
    summary: Medium | None = None
    notices: list[QualityNotice] = Field(default_factory=list, max_length=20)
    components: list[QualityComponent] = Field(default_factory=list, max_length=20)
    recommendations: list[QualityRecommendation] = Field(default_factory=list, max_length=100)
    tables: list[QualityTable] = Field(default_factory=list, max_length=1000)
    facts: list[QualityFact] = Field(default_factory=list, max_length=30)
    findings: list[QualityFinding] = Field(default_factory=list, max_length=100)
    measured_at: datetime
    published_at: datetime | None = None
    version: Short | None = None

    model_config = ConfigDict(extra="ignore", populate_by_name=True, allow_inf_nan=False)

    @field_validator("measured_at", "published_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("must include a timezone, for example 2026-11-05T06:00:00Z")
        return value

    def stored(self, package_table_ids: set[str]) -> dict[str, Any]:
        tables = [t for t in self.tables if t.table_id in package_table_ids]
        return self.model_copy(update={"tables": tables}).model_dump(mode="json", by_alias=True)


_SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}


def top_notice(report: dict[str, Any]) -> dict[str, Any] | None:
    notices = report.get("notices") or []
    if not notices:
        return None
    return sorted(notices, key=lambda n: _SEVERITY_RANK.get(n.get("severity") or "info", 3))[0]


def reports_shown() -> bool:
    from app.switches import switch_value

    return bool(switch_value("package_quality_report"))


def shown_report(package_id: str) -> dict[str, Any] | None:
    if not reports_shown():
        return None
    return stored_report(package_id)


def stored_report(package_id: str) -> dict[str, Any] | None:
    from src.repositories import RequiresPostgresBackend, data_package_quality_reports_repo

    try:
        row = data_package_quality_reports_repo().get(package_id)
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning("quality report unavailable for %s", package_id, exc_info=True)
        return None
    return _report_from_row(package_id, row)


def _report_from_row(package_id: str, row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    try:
        return QualityReport.model_validate(row["document"]).model_dump(mode="json", by_alias=True)
    except Exception:
        logger.warning("stored quality report for %s no longer validates", package_id, exc_info=True)
        return None


def report_summary(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report:
        return None
    notice = top_notice(report)
    return {
        "source": (report.get("source") or {}).get("name"),
        "score": report.get("score"),
        "grade": report.get("grade"),
        "provisional": bool(report.get("provisional")),
        "summary": report.get("summary"),
        "notice": {"severity": notice.get("severity"), "label": notice.get("label"), "text": notice.get("text")}
        if notice
        else None,
        "measured_at": report.get("measured_at"),
    }


def table_quality(table_id: str, user: Any, conn: Any = None) -> list[dict[str, Any]]:
    if not reports_shown():
        return []
    from app.services.restricted_tables import package_page_url, readable_packages_of_table

    out = []
    for pkg in readable_packages_of_table(user, table_id, conn):
        report = stored_report(pkg["id"])
        summary = report_summary(report)
        if not report or not summary:
            continue
        mark = next((t for t in report.get("tables") or [] if t.get("table_id") == table_id), None)
        out.append(
            {
                "package": {"id": pkg["id"], "slug": pkg["slug"], "name": pkg["name"]},
                "table": mark,
                "report": {
                    **summary,
                    "recommendations": (report.get("recommendations") or [])[:3],
                    "recommendation_count": len(report.get("recommendations") or []),
                    "finding_count": len(report.get("findings") or []),
                },
                "full_report": package_page_url(pkg["slug"]),
            }
        )
    return out


def catalog_quality(user: Any, table_ids: Any, conn: Any = None) -> dict[str, dict[str, Any]]:
    if not reports_shown():
        return {}
    wanted = set(table_ids)
    if not wanted:
        return {}
    from app.services.restricted_tables import _visible_package_ids
    from app.api.stack_views import require_readable_package
    from app.auth.session_principal import PRINCIPAL_TYPES
    from fastapi import HTTPException
    from src.repositories import RequiresPostgresBackend, data_package_quality_reports_repo, data_packages_repo

    try:
        repo = data_packages_repo()
        members = {pid: tids for pid, tids in repo.list_member_ids_bulk().items() if wanted.intersection(tids)}
        if not members:
            return {}
        rows = data_package_quality_reports_repo().get_many(sorted(members))
        if not rows:
            return {}
        packages = {pid: repo.get(pid) for pid in rows}
        packages = {pid: p for pid, p in packages.items() if p}
        if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
            visible = _visible_package_ids(user, conn)
            readable = [pid for pid in packages if pid in visible]
        else:
            readable = []
            for pid, pkg in packages.items():
                try:
                    require_readable_package(user, pkg, conn)
                except HTTPException:
                    continue
                readable.append(pid)
        out: dict[str, dict[str, Any]] = {}
        for pid in sorted(readable, key=lambda p: (packages[p].get("name") or "", p)):
            report = _report_from_row(pid, rows[pid])
            if not report:
                continue
            marks: dict[Any, dict[str, Any]] = {}
            for t in report.get("tables") or []:
                marks.setdefault(t.get("table_id"), t)
            package = {"id": pid, "slug": packages[pid]["slug"], "name": packages[pid]["name"]}
            for tid in wanted.intersection(members[pid]):
                if tid in out:
                    continue
                mark = marks.get(tid)
                out[tid] = {
                    "package": package,
                    "table": {
                        "score": mark.get("score"),
                        "grade": mark.get("grade"),
                        "provisional": bool(mark.get("provisional")),
                    }
                    if mark
                    else None,
                    "score": report.get("score"),
                    "grade": report.get("grade"),
                    "provisional": bool(report.get("provisional")),
                    "measured_at": report.get("measured_at"),
                }
        return out
    except RequiresPostgresBackend:
        return {}
    except Exception:
        logger.warning("catalog quality marks could not be resolved", exc_info=True)
        return {}
