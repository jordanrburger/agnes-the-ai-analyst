from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import quote, unquote

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from src.sql_ident import quote_ident
from src.data_apps.approval_wording import ApprovalWording, ApprovalWordingError, parse_approval

VIEWS_FILE = "agnes-config/views.json"
VIEWS_FILE_MAX_BYTES = 262144
MAX_VIEWS = 50
MAX_PARAMETERS = 20
MAX_TABS = 20
MAX_METRICS = 50
MAX_CHARTS = 50
MAX_ABOUT_CHARS = 2000
MAX_LABEL_CHARS = 100
DIRECTIONS = ("higher_is_worse", "lower_is_worse")
METRIC_SHAPES = ("number", "series")
MAX_SQL_CHARS = 20000
MAX_DESCRIPTION_CHARS = 500
MAX_STRING_VALUE_CHARS = 1000
DEFAULT_ROW_LIMIT = 1000
HARD_MAX_ROW_LIMIT = 5000
PARAMETER_TYPES = ("string", "number", "date")
MAX_ONE_OF = 100
MAX_UI_TARGETS = 30
UI_TARGET_KINDS = ("navigate", "open", "fill", "click")
UI_KEYS = frozenset({"targets"})
UI_TARGET_KEYS = frozenset({"name", "description", "kind", "parameters", "destructive", "tab"})
MAX_IDENTITY_HEADERS = 10
MAX_PROGRESS = 10
MAX_TRUST_TABS = 50
MAX_TRUST_LABELS = 200
TRUST_LABEL_MAX = 80
PERIOD_FORMATS = ("YYYYMM", "YYYY-MM")
ACTION_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
IDENTITY_FIELDS = ("email", "name", "id", "agent", "acting_as")

_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_PARAM_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_LOCATION_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
VIEWER_KEYS = frozenset({"tab", "chat", "settings", "ops", "ask", "flag"})
_TAB_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_NUMERIC = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_ENCODED_PATH_CHAR = re.compile(r"%(?:2e|2f|5c)", re.IGNORECASE)
_TABLE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
_HEADER_NAME = re.compile(r"x-[a-z0-9-]{1,60}")
_BRACED = re.compile(r"\{([A-Za-z0-9_]*)\}")


class ViewsError(Exception):
    def __init__(self, code: str, detail: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class ViewParameter:
    name: str
    type: str
    required: bool = False
    default: Any = None
    description: str = ""
    one_of: tuple[str | int | float, ...] = ()

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "type": self.type, "required": self.required}
        if self.one_of:
            out["oneOf"] = list(self.one_of)
        if self.default is not None:
            out["default"] = self.default
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class ViewDeclaration:
    name: str
    description: str
    parameters: tuple[ViewParameter, ...]
    sql: str
    row_limit: int
    source: str = field(default="sql")
    tab: str = ""

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "parameters": [p.public() for p in self.parameters],
            "row_limit": self.row_limit,
            "source": self.source,
        }
        if self.tab:
            out["tab"] = self.tab
        return out


@dataclass(frozen=True)
class TabDeclaration:
    id: str
    label: str
    path: str
    description: str = ""

    def public(self) -> dict[str, str]:
        out = {"id": self.id, "label": self.label, "path": self.path}
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class MetricDeclaration:
    name: str
    label: str
    description: str
    unit: str = ""
    view: str = ""
    action: str = ""
    warning: int | float | None = None
    critical: int | float | None = None
    direction: str = ""
    tab: str = ""
    shape: str = ""

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "label": self.label, "description": self.description}
        if self.unit:
            out["unit"] = self.unit
        if self.view:
            out["view"] = self.view
        if self.action:
            out["action"] = self.action
        thresholds = {k: v for k, v in (("warning", self.warning), ("critical", self.critical)) if v is not None}
        if thresholds:
            out["thresholds"] = thresholds
        if self.direction:
            out["direction"] = self.direction
        if self.shape:
            out["shape"] = self.shape
        if self.tab:
            out["tab"] = self.tab
        return out


@dataclass(frozen=True)
class ChartDeclaration:
    name: str
    title: str
    description: str
    metric: str = ""
    goal: str = ""
    tab: str = ""

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "title": self.title, "description": self.description}
        if self.metric:
            out["metric"] = self.metric
        if self.goal:
            out["goal"] = self.goal
        if self.tab:
            out["tab"] = self.tab
        return out


@dataclass(frozen=True)
class ActionDeclaration:
    name: str
    description: str
    method: str
    path: str
    parameters: tuple[ViewParameter, ...]
    tab: str = ""
    read_only: bool = False
    approval: ApprovalWording | None = None

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "method": self.method,
            "parameters": [p.public() for p in self.parameters],
            "read_only": self.read_only,
        }
        if self.tab:
            out["tab"] = self.tab
        if self.approval is not None:
            out["approval"] = self.approval.public()
        return out


@dataclass(frozen=True)
class ProgressDeclaration:
    """How far along a report is for a month, from one of the app's read actions.

    ``report`` matches the ``report`` agents put on their flags (``close``), so the server can show the
    app's own progress next to the flags for that report and month.
    """

    report: str
    action: str
    period_parameter: str
    period_format: str = "YYYY-MM"

    def public(self) -> dict[str, Any]:
        return {
            "report": self.report,
            "action": self.action,
            "period_parameter": self.period_parameter,
            "period_format": self.period_format,
        }


@dataclass(frozen=True)
class TrustDeclaration:
    """Whether the data behind a month's numbers can be trusted, from one of the app's read actions.

    The action answers ``ok``, ``stale`` (imported too long ago) or ``blocked`` (a company's data for
    the month is missing or a data check failed). The server asks it for the pages in ``tabs`` and shows
    an Old data bar or a Not ready stop above them. ``month_parameter`` names the plain parameter
    the app reports for the month on screen; ``details_tab`` and ``sources_tab`` are where the
    person goes to see what failed and where the data comes from. ``labels`` turns the app's
    company codes into names, ``currency`` formats amounts in the reasons.
    """

    action: str
    period_parameter: str
    period_format: str = "YYYY-MM"
    tabs: tuple[str, ...] = ()
    month_parameter: str = ""
    details_tab: str = ""
    sources_tab: str = ""
    labels: tuple[tuple[str, str], ...] = ()
    currency: str = ""

    def label(self, code: str) -> str:
        return next((name for key, name in self.labels if key == code), code)

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {"tabs": list(self.tabs)}
        for key in ("month_parameter", "details_tab", "sources_tab"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out


@dataclass(frozen=True)
class UiTargetDeclaration:
    name: str
    description: str
    kind: str
    parameters: tuple[ViewParameter, ...] = ()
    destructive: bool = False
    tab: str = ""

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "parameters": [p.public() for p in self.parameters],
            "destructive": self.destructive,
        }
        if self.tab:
            out["tab"] = self.tab
        return out


@dataclass(frozen=True)
class ViewsDeclaration:
    views: tuple[ViewDeclaration, ...]
    tabs: tuple[TabDeclaration, ...]
    about: str = ""
    metrics: tuple[MetricDeclaration, ...] = ()
    charts: tuple[ChartDeclaration, ...] = ()
    actions: tuple[ActionDeclaration, ...] = ()
    identity_headers: tuple[tuple[str, str], ...] = ()
    ui_targets: tuple[UiTargetDeclaration, ...] = ()
    progress: tuple[ProgressDeclaration, ...] = ()
    trust: TrustDeclaration | None = None

    def get_progress(self, report: str) -> ProgressDeclaration | None:
        return next((p for p in self.progress if p.report == report), None)

    def get_ui_target(self, name: str) -> UiTargetDeclaration | None:
        return next((t for t in self.ui_targets if t.name == name), None)

    def get(self, name: str) -> ViewDeclaration | None:
        return next((v for v in self.views if v.name == name), None)

    def get_action(self, name: str) -> ActionDeclaration | None:
        return next((a for a in self.actions if a.name == name), None)


def _expected(parameter: ViewParameter) -> str:
    if parameter.one_of:
        return "one of: " + ", ".join(str(choice) for choice in parameter.one_of)
    return parameter.type


def _invalid(code: str, **detail: Any) -> ViewsError:
    return ViewsError(code, detail)


def _coerce_number(value: Any) -> int | float:
    if isinstance(value, bool):
        raise ValueError("boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("not finite")
        return value
    if isinstance(value, str) and _NUMERIC.fullmatch(value.strip()):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("not finite")
        text = value.strip().lstrip("+")
        return int(text) if re.fullmatch(r"-?\d+", text) else number
    raise ValueError("not a number")


def coerce_choice(parameter: ViewParameter, value: Any) -> str | int | float:
    coerced = coerce_value(parameter.type, value)
    if parameter.one_of and coerced not in parameter.one_of:
        raise ValueError("not an allowed value")
    return coerced


def coerce_value(parameter_type: str, value: Any) -> str | int | float:
    if parameter_type == "string":
        if not isinstance(value, str) or len(value) > MAX_STRING_VALUE_CHARS or "\x00" in value:
            raise ValueError("not a string")
        return value
    if parameter_type == "number":
        return _coerce_number(value)
    if parameter_type == "date":
        if not isinstance(value, str):
            raise ValueError("not a date")
        return date.fromisoformat(value).isoformat()
    raise ValueError("unknown type")


def _parse_parameter(raw: Any, view: str) -> ViewParameter:
    if not isinstance(raw, dict):
        raise _invalid("view_parameter_invalid", view=view)
    name = raw.get("name")
    if not isinstance(name, str) or not _PARAM_NAME.fullmatch(name):
        raise _invalid("view_parameter_invalid", view=view, field="name")
    ptype = raw.get("type", "string")
    if ptype not in PARAMETER_TYPES:
        raise _invalid("view_parameter_invalid", view=view, parameter=name, field="type", allowed=list(PARAMETER_TYPES))
    required = raw.get("required", False)
    if not isinstance(required, bool):
        raise _invalid("view_parameter_invalid", view=view, parameter=name, field="required")
    description = raw.get("description", "")
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION_CHARS:
        raise _invalid("view_parameter_invalid", view=view, parameter=name, field="description")
    default = raw.get("default")
    if default is not None:
        try:
            default = coerce_value(ptype, default)
        except (ValueError, TypeError) as exc:
            raise _invalid("view_parameter_invalid", view=view, parameter=name, field="default") from exc
    raw_choices = raw.get("oneOf", raw.get("enum"))
    one_of: tuple[str | int | float, ...] = ()
    if raw_choices is not None:
        if not isinstance(raw_choices, list) or not raw_choices or len(raw_choices) > MAX_ONE_OF:
            raise _invalid("view_parameter_invalid", view=view, parameter=name, field="oneOf", max=MAX_ONE_OF)
        try:
            one_of = tuple(coerce_value(ptype, choice) for choice in raw_choices)
        except (ValueError, TypeError) as exc:
            raise _invalid("view_parameter_invalid", view=view, parameter=name, field="oneOf") from exc
        if default is not None and default not in one_of:
            raise _invalid("view_parameter_invalid", view=view, parameter=name, field="default")
    return ViewParameter(
        name=name, type=ptype, required=required, default=default, description=description, one_of=one_of
    )


def _placeholder_names(tree: exp.Query) -> set[str]:
    names: set[str] = set()
    for node in tree.find_all(exp.Placeholder, exp.Parameter):
        label = node.this if isinstance(node, exp.Placeholder) else None
        if not isinstance(label, str) or not _PARAM_NAME.fullmatch(label):
            raise _invalid("view_sql_placeholder_unsupported", sql_placeholder=node.sql())
        names.add(label)
    return names


def parse_view_sql(sql: str) -> exp.Query:
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except SqlglotError as exc:
        raise _invalid("view_sql_invalid", message=str(exc)[:200]) from exc
    statements = [s for s in statements if s is not None]
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise _invalid("view_sql_not_a_select")
    return statements[0]


def _parse_view(raw: Any) -> ViewDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("views_file_invalid_shape", expected="each view is an object")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("view_name_invalid", view=name if isinstance(name, str) else None)
    description = raw.get("description", "")
    if not isinstance(description, str) or len(description) > MAX_DESCRIPTION_CHARS:
        raise _invalid("view_description_invalid", view=name)
    raw_params = raw.get("parameters", [])
    if not isinstance(raw_params, list) or len(raw_params) > MAX_PARAMETERS:
        raise _invalid("view_parameters_invalid", view=name, max=MAX_PARAMETERS)
    parameters = tuple(_parse_parameter(p, name) for p in raw_params)
    if len({p.name for p in parameters}) != len(parameters):
        raise _invalid("view_parameter_duplicate", view=name)

    sql = raw.get("sql")
    table = raw.get("table")
    if (sql is None) == (table is None):
        raise _invalid("view_source_invalid", view=name, expected="exactly one of sql or table")
    source = "sql"
    if table is not None:
        if not isinstance(table, str) or not _TABLE_REF.fullmatch(table):
            raise _invalid("view_table_invalid", view=name)
        if parameters:
            raise _invalid("view_table_with_parameters", view=name)
        sql = f"SELECT * FROM {quote_ident(table)}"
        source = "table"
    elif not isinstance(sql, str) or not sql.strip() or len(sql) > MAX_SQL_CHARS:
        raise _invalid("view_sql_invalid", view=name, max_chars=MAX_SQL_CHARS)
    else:
        tree = parse_view_sql(sql)
        used = _placeholder_names(tree)
        declared = {p.name for p in parameters}
        if used - declared:
            raise _invalid("view_sql_undeclared_parameter", view=name, parameters=sorted(used - declared))
        if declared - used:
            raise _invalid("view_parameter_unused", view=name, parameters=sorted(declared - used))

    row_limit = raw.get("row_limit", DEFAULT_ROW_LIMIT)
    if isinstance(row_limit, bool) or not isinstance(row_limit, int) or row_limit < 1:
        raise _invalid("view_row_limit_invalid", view=name, max=HARD_MAX_ROW_LIMIT)
    return ViewDeclaration(
        name=name,
        description=description,
        parameters=parameters,
        sql=sql.strip(),
        row_limit=min(row_limit, HARD_MAX_ROW_LIMIT),
        source=source,
        tab=_tab_ref(raw, "view_invalid", view=name),
    )


def _tab_ref(raw: dict[str, Any], code: str, **detail: Any) -> str:
    value = raw.get("tab", "")
    if not isinstance(value, str) or (value and not _TAB_ID.fullmatch(value)):
        raise _invalid(code, field="tab", **detail)
    return value


def _safe_tab_query(query: str) -> bool:
    if any(c in query for c in ("\\", "#", "?")) or any(ord(c) < 33 for c in query):
        return False
    try:
        decoded = unquote(query, errors="strict")
    except UnicodeDecodeError:
        return False
    return not any(c in decoded for c in ("\\", "#")) and not any(ord(c) < 32 for c in decoded)


def _safe_tab_path(path: Any) -> bool:
    if not isinstance(path, str) or len(path) > 500:
        return False
    path, mark, query = path.partition("?")
    if mark and not _safe_tab_query(query):
        return False
    if (
        not path.startswith("/")
        or path.startswith("//")
        or any(c in path for c in ("\\", "#"))
        or any(ord(c) < 32 for c in path)
        or _ENCODED_PATH_CHAR.search(path)
    ):
        return False
    try:
        decoded = unquote(path, errors="strict")
    except UnicodeDecodeError:
        return False
    if any(c in decoded for c in ("\\", "?", "#")) or any(ord(c) < 32 for c in decoded):
        return False
    return not any(part in (".", "..") for part in decoded.split("/"))


def _parse_tab(raw: Any) -> TabDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("tab_invalid")
    tab_id, label, path = raw.get("id"), raw.get("label"), raw.get("path", "/")
    if not isinstance(tab_id, str) or not _TAB_ID.fullmatch(tab_id):
        raise _invalid("tab_invalid", field="id")
    if not isinstance(label, str) or not label.strip() or len(label) > 100:
        raise _invalid("tab_invalid", tab=tab_id, field="label")
    if not _safe_tab_path(path):
        raise _invalid("tab_invalid", tab=tab_id, field="path")
    description = _text(raw, "description", "tab_invalid", MAX_DESCRIPTION_CHARS, tab=tab_id)
    return TabDeclaration(id=tab_id, label=label.strip(), path=path, description=description)


def _text(raw: dict[str, Any], key: str, code: str, max_chars: int, **detail: Any) -> str:
    value = raw.get(key, "")
    if not isinstance(value, str) or len(value) > max_chars:
        raise _invalid(code, field=key, max_chars=max_chars, **detail)
    return value.strip()


def _parse_metric(raw: Any) -> MetricDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("metric_invalid")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("metric_invalid", field="name")
    label = _text(raw, "label", "metric_invalid", MAX_LABEL_CHARS, metric=name)
    if not label:
        raise _invalid("metric_invalid", metric=name, field="label")
    description = _text(raw, "description", "metric_invalid", MAX_DESCRIPTION_CHARS, metric=name)
    unit = _text(raw, "unit", "metric_invalid", 30, metric=name)
    view = raw.get("view", "")
    if not isinstance(view, str):
        raise _invalid("metric_invalid", metric=name, field="view")
    action = raw.get("action", "")
    if not isinstance(action, str):
        raise _invalid("metric_invalid", metric=name, field="action")
    if view and action:
        raise _invalid("metric_source_ambiguous", metric=name)
    direction = raw.get("direction", "")
    if direction != "" and direction not in DIRECTIONS:
        raise _invalid("metric_invalid", metric=name, field="direction", allowed=list(DIRECTIONS))
    shape = raw.get("shape", "")
    if shape != "" and shape not in METRIC_SHAPES:
        raise _invalid("metric_invalid", metric=name, field="shape", allowed=list(METRIC_SHAPES))
    thresholds = raw.get("thresholds", {})
    if not isinstance(thresholds, dict) or set(thresholds) - {"warning", "critical"}:
        raise _invalid("metric_invalid", metric=name, field="thresholds")
    values: dict[str, int | float | None] = {"warning": None, "critical": None}
    for key, value in thresholds.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _invalid("metric_invalid", metric=name, field=f"thresholds.{key}")
        values[key] = value
    return MetricDeclaration(
        name=name,
        label=label,
        description=description,
        unit=unit,
        view=view,
        action=action,
        warning=values["warning"],
        critical=values["critical"],
        direction=direction,
        shape=shape,
        tab=_tab_ref(raw, "metric_invalid", metric=name),
    )


def _parse_chart(raw: Any) -> ChartDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("chart_invalid")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("chart_invalid", field="name")
    title = _text(raw, "title", "chart_invalid", MAX_LABEL_CHARS, chart=name)
    if not title:
        raise _invalid("chart_invalid", chart=name, field="title")
    description = _text(raw, "description", "chart_invalid", MAX_DESCRIPTION_CHARS, chart=name)
    goal = _text(raw, "goal", "chart_invalid", MAX_DESCRIPTION_CHARS, chart=name)
    metric = raw.get("metric", "")
    if not isinstance(metric, str):
        raise _invalid("chart_invalid", chart=name, field="metric")
    return ChartDeclaration(
        name=name,
        title=title,
        description=description,
        metric=metric,
        goal=goal,
        tab=_tab_ref(raw, "chart_invalid", chart=name),
    )


def _parse_catalogue(
    data: dict[str, Any], views: tuple[ViewDeclaration, ...]
) -> tuple[str, tuple[MetricDeclaration, ...], tuple[ChartDeclaration, ...]]:
    about = data.get("about", "")
    if not isinstance(about, str) or len(about) > MAX_ABOUT_CHARS:
        raise _invalid("about_invalid", max_chars=MAX_ABOUT_CHARS)
    raw_metrics = data.get("metrics", [])
    raw_charts = data.get("charts", [])
    if not isinstance(raw_metrics, list) or not isinstance(raw_charts, list):
        raise _invalid("views_file_invalid_shape", expected='"metrics" and "charts" are lists')
    if len(raw_metrics) > MAX_METRICS:
        raise _invalid("views_file_too_many_metrics", max=MAX_METRICS)
    if len(raw_charts) > MAX_CHARTS:
        raise _invalid("views_file_too_many_charts", max=MAX_CHARTS)
    metrics = tuple(_parse_metric(m) for m in raw_metrics)
    if len({m.name for m in metrics}) != len(metrics):
        raise _invalid("metric_duplicate")
    charts = tuple(_parse_chart(c) for c in raw_charts)
    if len({c.name for c in charts}) != len(charts):
        raise _invalid("chart_duplicate")
    view_names = {v.name for v in views}
    for metric in metrics:
        if metric.view and metric.view not in view_names:
            raise _invalid("metric_view_unknown", metric=metric.name, view=metric.view)
    metric_names = {m.name for m in metrics}
    for chart in charts:
        if chart.metric and chart.metric not in metric_names:
            raise _invalid("chart_metric_unknown", chart=chart.name, metric=chart.metric)
    return about.strip(), metrics, charts


def _safe_action_path(path: Any) -> bool:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or len(path) > 300
        or any(c in path for c in ("\\", "?", "#"))
        or any(ord(c) < 32 for c in path)
        or _ENCODED_PATH_CHAR.search(path)
    ):
        return False
    return ".." not in unquote(path).split("/")


def _parse_action(raw: Any) -> ActionDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("action_invalid", expected="each action is an object")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("action_name_invalid", action=name if isinstance(name, str) else None)
    description = raw.get("description", "")
    if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION_CHARS:
        raise _invalid("action_description_invalid", action=name)
    method = raw.get("method", "POST")
    if not isinstance(method, str) or method.upper() not in ACTION_METHODS:
        raise _invalid("action_method_invalid", action=name, allowed=list(ACTION_METHODS))
    path = raw.get("path")
    if not _safe_action_path(path):
        raise _invalid("action_path_invalid", action=name)
    raw_params = raw.get("parameters", [])
    if not isinstance(raw_params, list) or len(raw_params) > MAX_PARAMETERS:
        raise _invalid("action_parameters_invalid", action=name, max=MAX_PARAMETERS)
    parameters = tuple(_parse_parameter(p, name) for p in raw_params)
    if len({p.name for p in parameters}) != len(parameters):
        raise _invalid("action_parameter_duplicate", action=name)
    by_name = {p.name: p for p in parameters}
    in_path = _BRACED.findall(path)
    for placeholder in in_path:
        parameter = by_name.get(placeholder)
        if parameter is None:
            raise _invalid("action_path_undeclared_parameter", action=name, parameter=placeholder)
        if parameter.type == "number" or not (parameter.required or parameter.default is not None):
            raise _invalid("action_path_parameter_invalid", action=name, parameter=placeholder)
    tab = raw.get("tab", "")
    if not isinstance(tab, str):
        raise _invalid("action_tab_unknown", action=name, tab=tab)
    read_only = raw.get("read_only", False)
    if not isinstance(read_only, bool):
        raise _invalid("action_invalid", action=name, field="read_only")
    if method.upper() == "GET" and not read_only:
        raise _invalid("action_get_requires_read_only", action=name)
    try:
        approval = parse_approval(raw.get("approval"), name, [p.name for p in parameters])
    except ApprovalWordingError as exc:
        raise _invalid(exc.code, **exc.detail) from exc
    return ActionDeclaration(
        name=name,
        description=description,
        method=method.upper(),
        path=path,
        parameters=parameters,
        tab=tab,
        read_only=read_only,
        approval=approval,
    )


def _parse_ui_target(raw: Any) -> UiTargetDeclaration:
    if not isinstance(raw, dict):
        raise _invalid("ui_target_invalid", expected="each target is an object")
    unknown = sorted(str(k) for k in set(raw) - UI_TARGET_KEYS)
    if unknown:
        raise _invalid("ui_target_invalid", keys=unknown, allowed=sorted(UI_TARGET_KEYS))
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise _invalid("ui_target_name_invalid", target=name if isinstance(name, str) else None)
    description = raw.get("description", "")
    if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION_CHARS:
        raise _invalid("ui_target_description_invalid", target=name)
    kind = raw.get("kind")
    if kind not in UI_TARGET_KINDS:
        raise _invalid("ui_target_kind_invalid", target=name, allowed=list(UI_TARGET_KINDS))
    raw_params = raw.get("parameters", [])
    if not isinstance(raw_params, list) or len(raw_params) > MAX_PARAMETERS:
        raise _invalid("ui_target_parameters_invalid", target=name, max=MAX_PARAMETERS)
    parameters = tuple(_parse_parameter(p, name) for p in raw_params)
    if len({p.name for p in parameters}) != len(parameters):
        raise _invalid("ui_target_parameter_duplicate", target=name)
    destructive = raw.get("destructive", False)
    if not isinstance(destructive, bool):
        raise _invalid("ui_target_invalid", target=name, field="destructive")
    tab = _tab_ref(raw, "ui_target_invalid", target=name)
    if tab and kind != "navigate":
        raise _invalid("ui_target_invalid", target=name, field="tab", expected="only a navigate target names a tab")
    return UiTargetDeclaration(
        name=name,
        description=description.strip(),
        kind=kind,
        parameters=parameters,
        destructive=destructive,
        tab=tab,
    )


def _parse_ui(raw: Any) -> tuple[UiTargetDeclaration, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise _invalid("views_file_invalid_shape", expected='"ui" is an object with a "targets" list')
    unknown = sorted(str(k) for k in set(raw) - UI_KEYS)
    if unknown:
        raise _invalid("ui_invalid", keys=unknown, allowed=sorted(UI_KEYS))
    raw_targets = raw.get("targets", [])
    if not isinstance(raw_targets, list):
        raise _invalid("views_file_invalid_shape", expected='"ui.targets" is a list')
    if len(raw_targets) > MAX_UI_TARGETS:
        raise _invalid("views_file_too_many_ui_targets", max=MAX_UI_TARGETS)
    targets = tuple(_parse_ui_target(t) for t in raw_targets)
    if len({t.name for t in targets}) != len(targets):
        raise _invalid("ui_target_name_duplicate")
    return targets


def _parse_identity_headers(raw: Any) -> tuple[tuple[str, str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict) or len(raw) > MAX_IDENTITY_HEADERS:
        raise _invalid("identity_headers_invalid", max=MAX_IDENTITY_HEADERS)
    out: list[tuple[str, str]] = []
    for header, template in raw.items():
        if not isinstance(header, str) or not _HEADER_NAME.fullmatch(header) or header.startswith("x-agnes"):
            raise _invalid("identity_header_name_invalid", header=header if isinstance(header, str) else None)
        if (
            not isinstance(template, str)
            or len(template) > 200
            or not template.isascii()
            or any(ord(c) < 32 for c in template)
        ):
            raise _invalid("identity_header_value_invalid", header=header)
        unknown = sorted({f for f in _BRACED.findall(template) if f not in IDENTITY_FIELDS})
        if unknown:
            raise _invalid(
                "identity_header_value_invalid", header=header, fields=unknown, allowed=list(IDENTITY_FIELDS)
            )
        out.append((header, template))
    return tuple(out)


def _parse_progress(raw: Any, actions: tuple[ActionDeclaration, ...]) -> tuple[ProgressDeclaration, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_PROGRESS:
        raise _invalid("views_file_invalid_shape", expected='"progress" is a list', max=MAX_PROGRESS)
    out: list[ProgressDeclaration] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"report", "action", "period_parameter", "period_format"}:
            raise _invalid("progress_invalid")
        report, action, period = item.get("report"), item.get("action"), item.get("period_parameter")
        if not isinstance(report, str) or not _NAME.fullmatch(report):
            raise _invalid("progress_invalid", field="report")
        if not isinstance(period, str) or not _PARAM_NAME.fullmatch(period):
            raise _invalid("progress_invalid", report=report, field="period_parameter")
        period_format = item.get("period_format", "YYYY-MM")
        if period_format not in PERIOD_FORMATS:
            raise _invalid("progress_invalid", report=report, field="period_format", allowed=list(PERIOD_FORMATS))
        source = next((a for a in actions if a.name == action), None)
        if source is None:
            raise _invalid("progress_action_unknown", report=report, action=action)
        if not source.read_only:
            raise _invalid("progress_action_not_read_only", report=report, action=action)
        names = {p.name for p in source.parameters}
        needs = sorted(p.name for p in source.parameters if p.required and p.default is None and p.name != period)
        if period not in names or needs:
            raise _invalid("progress_parameter_mismatch", report=report, action=action, parameters=needs)
        out.append(ProgressDeclaration(report=report, action=str(action), period_parameter=period, period_format=period_format))
    if len({p.report for p in out}) != len(out):
        raise _invalid("progress_report_duplicate")
    return tuple(out)


_TRUST_KEYS = {
    "action",
    "period_parameter",
    "period_format",
    "tabs",
    "month_parameter",
    "details_tab",
    "sources_tab",
    "labels",
    "currency",
}


def _parse_trust(
    raw: Any, actions: tuple[ActionDeclaration, ...], tab_ids: set[str]
) -> TrustDeclaration | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - _TRUST_KEYS:
        raise _invalid("trust_invalid", allowed=sorted(_TRUST_KEYS))
    action, period = raw.get("action"), raw.get("period_parameter")
    if not isinstance(period, str) or not _PARAM_NAME.fullmatch(period):
        raise _invalid("trust_invalid", field="period_parameter")
    period_format = raw.get("period_format", "YYYY-MM")
    if period_format not in PERIOD_FORMATS:
        raise _invalid("trust_invalid", field="period_format", allowed=list(PERIOD_FORMATS))
    source = next((a for a in actions if a.name == action), None)
    if source is None:
        raise _invalid("trust_action_unknown", action=action)
    if not source.read_only:
        raise _invalid("trust_action_not_read_only", action=action)
    names = {p.name for p in source.parameters}
    needs = sorted(p.name for p in source.parameters if p.required and p.default is None and p.name != period)
    if period not in names or needs:
        raise _invalid("trust_parameter_mismatch", action=action, parameters=needs)
    period_type = next(p.type for p in source.parameters if p.name == period)
    if period_type == "date" or (period_type == "number" and period_format != "YYYYMM"):
        raise _invalid(
            "trust_parameter_mismatch", action=action, parameter=period, type=period_type, period_format=period_format
        )
    tabs = raw.get("tabs", [])
    if not isinstance(tabs, list) or len(tabs) > MAX_TRUST_TABS or not all(isinstance(t, str) for t in tabs):
        raise _invalid("trust_invalid", field="tabs", max=MAX_TRUST_TABS)
    for key in ("details_tab", "sources_tab"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            raise _invalid("trust_invalid", field=key)
    links = [raw.get("details_tab", ""), raw.get("sources_tab", "")]
    for tab in [*tabs, *links]:
        if tab and tab not in tab_ids:
            raise _invalid("trust_tab_unknown", tab=tab)
    for tab in links:
        if tab and tab in tabs:
            raise _invalid("trust_invalid", field="tabs", tab=tab, reason="details_tab and sources_tab stay uncovered")
    month = raw.get("month_parameter", "")
    if not isinstance(month, str) or (month and (not _LOCATION_KEY.fullmatch(month) or month in VIEWER_KEYS)):
        raise _invalid("trust_invalid", field="month_parameter", reserved=sorted(VIEWER_KEYS), max_length=32)
    raw_labels = raw.get("labels", {})
    if not isinstance(raw_labels, dict) or len(raw_labels) > MAX_TRUST_LABELS:
        raise _invalid("trust_invalid", field="labels", max=MAX_TRUST_LABELS)
    labels: list[tuple[str, str]] = []
    for code, name in raw_labels.items():
        if not isinstance(name, str) or not name.strip() or len(name) > TRUST_LABEL_MAX or len(code) > 128:
            raise _invalid("trust_invalid", field="labels", entity=code[:128])
        labels.append((code, " ".join(name.split())))
    currency = raw.get("currency", "")
    if not isinstance(currency, str) or (currency and not re.fullmatch(r"[A-Z]{3}", currency)):
        raise _invalid("trust_invalid", field="currency", expected="ISO 4217 code such as EUR")
    return TrustDeclaration(
        action=str(action),
        period_parameter=period,
        period_format=period_format,
        tabs=tuple(dict.fromkeys(tabs)),
        month_parameter=month,
        details_tab=links[0],
        sources_tab=links[1],
        labels=tuple(labels),
        currency=currency,
    )


def parse_views_file(raw: str, *, max_bytes: int = VIEWS_FILE_MAX_BYTES) -> ViewsDeclaration:
    if not isinstance(raw, str):
        raise _invalid("views_file_invalid_json")
    if len(raw.encode("utf-8")) > max_bytes:
        raise _invalid("views_file_too_large", max_bytes=max_bytes)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _invalid("views_file_invalid_json", error=str(exc)[:200]) from exc
    if not isinstance(data, dict):
        raise _invalid("views_file_invalid_shape", expected='{"views": [...], "tabs": [...]}')
    raw_views = data.get("views", [])
    raw_tabs = data.get("tabs", [])
    if not isinstance(raw_views, list) or not isinstance(raw_tabs, list):
        raise _invalid("views_file_invalid_shape", expected='{"views": [...], "tabs": [...]}')
    if len(raw_views) > MAX_VIEWS:
        raise _invalid("views_file_too_many_views", max=MAX_VIEWS)
    if len(raw_tabs) > MAX_TABS:
        raise _invalid("views_file_too_many_tabs", max=MAX_TABS)
    views = tuple(_parse_view(v) for v in raw_views)
    if len({v.name for v in views}) != len(views):
        raise _invalid("view_name_duplicate")
    tabs = tuple(_parse_tab(t) for t in raw_tabs)
    if len({t.id for t in tabs}) != len(tabs):
        raise _invalid("tab_duplicate")
    about, metrics, charts = _parse_catalogue(data, views)
    raw_actions = data.get("actions", [])
    if not isinstance(raw_actions, list):
        raise _invalid("views_file_invalid_shape", expected='"actions" is a list')
    actions = tuple(_parse_action(a) for a in raw_actions)
    if len({a.name for a in actions}) != len(actions):
        raise _invalid("action_name_duplicate")
    identity_headers = _parse_identity_headers(data.get("identity_headers"))
    if actions and not identity_headers:
        raise _invalid("identity_headers_missing")
    for metric in metrics:
        if not metric.action:
            continue
        source = next((a for a in actions if a.name == metric.action), None)
        if source is None:
            raise _invalid("metric_action_unknown", metric=metric.name, action=metric.action)
        if not source.read_only:
            raise _invalid("metric_action_not_read_only", metric=metric.name, action=metric.action)
        needs = sorted(p.name for p in source.parameters if p.required and p.default is None)
        if needs:
            raise _invalid("metric_parameter_required", metric=metric.name, action=metric.action, parameters=needs)
    ui_targets = _parse_ui(data.get("ui"))
    progress = _parse_progress(data.get("progress"), actions)
    tab_ids = {t.id for t in tabs}
    trust = _parse_trust(data.get("trust"), actions, tab_ids)
    for kind, items in (
        ("view", views),
        ("metric", metrics),
        ("chart", charts),
        ("action", actions),
        ("ui_target", ui_targets),
    ):
        for item in items:
            if item.tab and item.tab not in tab_ids:
                raise _invalid(f"{kind}_tab_unknown", **{kind: item.name}, tab=item.tab)
    return ViewsDeclaration(
        views=views,
        tabs=tabs,
        about=about,
        metrics=metrics,
        charts=charts,
        actions=actions,
        identity_headers=identity_headers,
        ui_targets=ui_targets,
        progress=progress,
        trust=trust,
    )


def bind_ui_target(target: UiTargetDeclaration, supplied: Mapping[str, Any] | None) -> dict[str, str | int | float]:
    supplied = dict(supplied or {})
    declared = {p.name: p for p in target.parameters}
    unknown = sorted(set(supplied) - set(declared))
    if unknown:
        raise _invalid("unknown_parameter", target=target.name, parameters=unknown)
    values: dict[str, str | int | float] = {}
    for parameter in target.parameters:
        if parameter.name in supplied and supplied[parameter.name] is not None:
            try:
                values[parameter.name] = coerce_choice(parameter, supplied[parameter.name])
            except (ValueError, TypeError) as exc:
                raise _invalid(
                    "invalid_parameter", target=target.name, parameter=parameter.name, expected=_expected(parameter)
                ) from exc
        elif parameter.default is not None:
            values[parameter.name] = parameter.default
        elif parameter.required:
            raise _invalid("missing_parameter", target=target.name, parameter=parameter.name)
    return values


def bind_action(action: ActionDeclaration, supplied: Mapping[str, Any] | None) -> tuple[str, dict[str, Any]]:
    values = bind_action_values(action, supplied)
    path = action.path
    in_path = set(_BRACED.findall(path))
    for placeholder in in_path:
        text = str(values[placeholder])
        if not text or set(text) <= {"."}:
            raise _invalid("invalid_parameter", action=action.name, parameter=placeholder, expected="a name")
        path = path.replace("{" + placeholder + "}", quote(text, safe=""))
    return path, {k: v for k, v in values.items() if k not in in_path}


def bind_action_values(action: ActionDeclaration, supplied: Mapping[str, Any] | None) -> dict[str, str | int | float]:
    supplied = dict(supplied or {})
    declared = {p.name: p for p in action.parameters}
    unknown = sorted(set(supplied) - set(declared))
    if unknown:
        raise _invalid("unknown_parameter", action=action.name, parameters=unknown)
    values: dict[str, str | int | float] = {}
    for parameter in action.parameters:
        if parameter.name in supplied and supplied[parameter.name] is not None:
            try:
                values[parameter.name] = coerce_choice(parameter, supplied[parameter.name])
            except (ValueError, TypeError) as exc:
                raise _invalid(
                    "invalid_parameter", action=action.name, parameter=parameter.name, expected=_expected(parameter)
                ) from exc
        elif parameter.default is not None:
            values[parameter.name] = parameter.default
        elif parameter.required:
            raise _invalid("missing_parameter", action=action.name, parameter=parameter.name)
    return values


def _literal(parameter_type: str, value: str | int | float) -> exp.Expression:
    if parameter_type == "string":
        return exp.Literal.string(str(value))
    if parameter_type == "date":
        return exp.Cast(this=exp.Literal.string(str(value)), to=exp.DataType.build("DATE"))
    number = float(value) if isinstance(value, float) else int(value)
    literal = exp.Literal.number(repr(abs(number)))
    return exp.Neg(this=literal) if number < 0 else literal


def bind_parameters(view: ViewDeclaration, supplied: Mapping[str, Any] | None) -> str:
    supplied = dict(supplied or {})
    declared = {p.name: p for p in view.parameters}
    unknown = sorted(set(supplied) - set(declared))
    if unknown:
        raise _invalid("unknown_parameter", view=view.name, parameters=unknown)
    values: dict[str, str | int | float] = {}
    for parameter in view.parameters:
        if parameter.name in supplied and supplied[parameter.name] is not None:
            try:
                values[parameter.name] = coerce_choice(parameter, supplied[parameter.name])
            except (ValueError, TypeError) as exc:
                raise _invalid(
                    "invalid_parameter", view=view.name, parameter=parameter.name, expected=_expected(parameter)
                ) from exc
        elif parameter.default is not None:
            values[parameter.name] = parameter.default
        elif parameter.required:
            raise _invalid("missing_parameter", view=view.name, parameter=parameter.name)
    if not view.parameters:
        return view.sql
    tree = parse_view_sql(view.sql)
    for node in list(tree.find_all(exp.Placeholder)):
        name = node.this
        if name not in values:
            if declared[name].required:
                raise _invalid("missing_parameter", view=view.name, parameter=name)
            node.replace(exp.Null())
            continue
        node.replace(_literal(declared[name].type, values[name]))
    return tree.sql(dialect="duckdb")
