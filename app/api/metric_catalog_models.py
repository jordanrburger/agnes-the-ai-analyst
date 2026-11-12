from typing import Any

from pydantic import BaseModel, ConfigDict


class OwnerRef(BaseModel):
    user_id: str
    email: str | None = None
    name: str | None = None


class ApprovalBlock(BaseModel):
    state: str
    reason: str | None = None
    approval_id: str | None = None
    definition_hash: str | None = None
    owner: OwnerRef | None = None
    approved_by: str | None = None
    approved_by_email: str | None = None
    approved_at: str | None = None
    admin_override: bool | None = None
    max_age_s: int | None = None
    contract: dict[str, Any] | None = None
    scope: str | None = None
    reference: dict[str, Any] | None = None
    refresh_on_open: bool | None = None
    filterable_dimensions: list[str] | None = None
    reader_time_range: bool | None = None


class MetricModelRef(BaseModel):
    slug: str
    title: str
    href: str


class ApprovalCapabilities(BaseModel):
    can_manage: bool
    can_assign_owner: bool


class MetricCatalogRow(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str | None = None
    display_name: str | None = None
    category: str | None = None
    domain: str | None = None
    source: str | None = None
    type: str | None = None
    unit: str | None = None
    grain: str | None = None
    table_name: str | None = None
    tables: Any = None
    synonyms: Any = None
    description_text: str | None = None
    model: MetricModelRef | None = None
    approval: ApprovalBlock | None = None
    capabilities: ApprovalCapabilities | None = None
    attention_reasons: list[str] | None = None


class MetricCatalog(BaseModel):
    metrics: list[MetricCatalogRow]
    count: int
    governance: bool | None = None
    facets: dict[str, dict[str, int]] | None = None


class MetricDetail(MetricCatalogRow):
    pass
