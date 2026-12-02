from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any

from src.artifacts import composed_content as grammar
from src.artifacts.errors import ArtifactError, TooLarge

COMPILER = "agnes-composed/1"
SCHEMA = 1
ROLES = ("design", "behaviour", "content", "data")
MAX_DATASETS = 50
TABLE_ROW_LIMIT = 200
READING_DATASET_CHARS = 100_000
STATIC_BASE = "/_static"
_STYLE_CLOSE_RE = re.compile(r"</\s*style", re.IGNORECASE)
_SCRIPT_BREAK_RE = re.compile(r"</\s*script|<!--", re.IGNORECASE)
_DESIGN_KEYS = frozenset({"system", "bundle", "css"})
_PART_KEYS = frozenset({"design", "behaviour", "content", "data"})
_DATASET_CALL_RE = re.compile(r"""Agnes\s*\.\s*dataset\s*\(\s*(['"])([^'"]{1,64})\1""")
_ID_REF_RES = (
    re.compile(r"""getElementById\(\s*(['"])([A-Za-z][A-Za-z0-9_-]{0,63})\1"""),
    re.compile(r"""querySelector(?:All)?\(\s*(['"])#([A-Za-z][A-Za-z0-9_-]{0,63})\1"""),
)
_CSS_ID_RE = re.compile(r"#([A-Za-z][A-Za-z0-9_-]{0,63})(?=[\s,.:>+~\[{)]|$)")
_CSS_CLASS_RE = re.compile(r"\.(-?[_A-Za-z][_A-Za-z0-9-]*)")
_CSS_BLOCK_RE = re.compile(r"\{[^{}]*\}")
_COMPONENT_REF_RE = re.compile(r"""(['"])(agnes-(?:chart|table|kpi))\1""")

BASE_CSS = """:root{color-scheme:light dark}
*,*::before,*::after{box-sizing:border-box}
body{margin:0;padding:2rem 1.25rem 4rem;background:var(--ds-background,Canvas);color:var(--ds-text,CanvasText);font-family:var(--ds-font-body,system-ui,-apple-system,"Segoe UI",sans-serif);line-height:1.6}
main{max-width:56rem;margin:0 auto}
h1,h2,h3,h4{font-family:var(--ds-font-heading,inherit);line-height:1.25}
a{color:var(--ds-accent,LinkText)}
img{max-width:100%;height:auto}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid var(--ds-border,GrayText);padding:.4rem .6rem;text-align:left;vertical-align:top}
.agnes-dataset-table{margin:.5rem 0 1.5rem;font-size:.9em}
.agnes-dataset-table summary{cursor:pointer;color:var(--ds-muted,GrayText)}"""

RUNTIME_JS = (
    "(function(){var cache={};function read(n){if(Object.prototype.hasOwnProperty.call(cache,n)){return cache[n];}"
    "var nodes=document.querySelectorAll('script[type=\"application/json\"][data-agnes-dataset]');"
    'for(var i=0;i<nodes.length;i++){if(nodes[i].getAttribute("data-agnes-dataset")===n){'
    "cache[n]=JSON.parse(nodes[i].textContent);return cache[n];}}return undefined;}"
    "var A=window.Agnes=window.Agnes||{};A.composed=true;"
    "A.dataset=function(n){var v=read(String(n));return v===undefined?undefined:JSON.parse(JSON.stringify(v));};"
    'A.datasets=function(){var out=[];var nodes=document.querySelectorAll(\'script[type="application/json"]'
    '[data-agnes-dataset]\');for(var i=0;i<nodes.length;i++){out.push(nodes[i].getAttribute("data-agnes-dataset"));}'
    "return out;};})();"
)


def _invalid(message: str, **extra: Any) -> ArtifactError:
    return ArtifactError("invalid_parts", 422, message, extra=extra or None)


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_value(value: Any) -> Any:
    return json.loads(canonical_json(value).decode("utf-8"))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Parts:
    design: dict[str, Any]
    behaviour: str
    content: str
    data: dict[str, Any] = field(default_factory=dict)

    def encoded(self) -> dict[tuple[str, str], bytes]:
        out: dict[tuple[str, str], bytes] = {
            ("design", ""): canonical_json(self.design),
            ("behaviour", ""): self.behaviour.encode("utf-8"),
            ("content", ""): self.content.encode("utf-8"),
        }
        for name, value in self.data.items():
            out[("data", name)] = canonical_json(value)
        return out

    def hashes(self) -> dict[str, Any]:
        encoded = self.encoded()
        return {
            "design": sha256(encoded[("design", "")]),
            "behaviour": sha256(encoded[("behaviour", "")]),
            "content": sha256(encoded[("content", "")]),
            "data": {name: sha256(encoded[("data", name)]) for name in sorted(self.data)},
        }

    def with_(self, **changes: Any) -> Parts:
        return replace(self, **changes)


def limits() -> tuple[int, int]:
    from app.instance_config import artifacts_limits

    cfg = artifacts_limits()
    return int(cfg["max_composed_part_bytes"]), int(cfg["max_composed_total_bytes"])


def check_sizes(parts: Parts) -> None:
    per_part, total = limits()
    used = 0
    for (role, name), data in parts.encoded().items():
        label = f"dataset {name}" if role == "data" else f"the {role} part"
        if len(data) > per_part:
            raise TooLarge(
                f"{label} is {len(data)} bytes, over the {per_part} byte limit for one part",
                hint="split it, or ask an admin to raise artifacts.limits.max_composed_part_bytes",
            )
        used += len(data)
    if used > total:
        raise TooLarge(
            f"the parts hold {used} bytes together, over the {total} byte limit",
            hint="shrink the parts, or ask an admin to raise artifacts.limits.max_composed_total_bytes",
        )


def check_css(css: str, where: str) -> None:
    from src.artifacts.designs import _is_executable

    if _STYLE_CLOSE_RE.search(css):
        raise _invalid(f"{where} contains '</style', which would end the style element")
    if _is_executable(css):
        raise _invalid(f"{where} contains executable code; scripts belong in the behaviour part")


def check_behaviour(script: str) -> None:
    if not isinstance(script, str):
        raise _invalid("the behaviour part must be text")
    if "\x00" in script:
        raise _invalid("the behaviour part contains a NUL character")
    if _SCRIPT_BREAK_RE.search(script):
        raise _invalid("the behaviour part contains '</script' or '<!--', which would break out of its script element")


def _design_ref(value: Any) -> str:
    from src.artifacts.page_settings import DESIGN_REF_RE

    if not isinstance(value, str) or not DESIGN_REF_RE.fullmatch(value.strip()):
        raise _invalid("design.system must be a pinned ds_<id>@<n> reference")
    return value.strip()


def check_design(raw: Any) -> dict[str, Any]:
    from app.instance_config import artifacts_limits
    from src.artifacts.designs import BUNDLED_FONTS_HREF, BundleError, DesignLimits, validate_bundle

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise _invalid("the design part must be an object with system, bundle and css")
    unknown = sorted(set(raw) - _DESIGN_KEYS)
    if unknown:
        raise _invalid(f"the design part has unknown keys: {', '.join(unknown)}")
    system = raw.get("system")
    bundle = raw.get("bundle")
    if system is not None and bundle is not None:
        raise _invalid("the design part takes a pinned design system or a local bundle, not both")
    css = raw.get("css") or ""
    if not isinstance(css, str):
        raise _invalid("design.css must be text")
    check_css(css, "design.css")
    out: dict[str, Any] = {"system": None, "bundle": None, "css": css}
    if system is not None:
        out["system"] = _design_ref(system)
    if isinstance(bundle, dict) and isinstance(bundle.get("fonts"), list):
        local = [item for item in bundle["fonts"] if isinstance(item, dict) and item.get("href") == BUNDLED_FONTS_HREF]
        bundle = {**bundle, "fonts": local}
    if bundle is not None:
        try:
            normalized, _ = validate_bundle(
                bundle, limits=DesignLimits.from_config(artifacts_limits()["design_systems"])
            )
        except BundleError as exc:
            raise ArtifactError(
                "invalid_parts",
                422,
                "design.bundle is not a valid design-system bundle",
                extra={"findings": list(getattr(exc, "findings", []) or [])[:20]},
            ) from exc
        out["bundle"] = normalized
    return out


def check_dataset_name(name: Any) -> str:
    if not isinstance(name, str) or not grammar.DATASET_NAME_RE.fullmatch(name):
        raise _invalid("a dataset name is a lowercase letter followed by up to 63 lowercase letters, digits, - or _")
    return name


def check_dataset(name: str, value: Any) -> Any:
    try:
        canonical_json(value)
    except (TypeError, ValueError) as exc:
        raise _invalid(f"dataset {name} is not plain JSON") from exc
    return value


def parse_parts(raw: Any) -> Parts:
    if not isinstance(raw, dict):
        raise _invalid("parts must be an object with design, behaviour, content and data")
    unknown = sorted(set(raw) - _PART_KEYS)
    if unknown:
        raise _invalid(f"parts has unknown keys: {', '.join(unknown)}")
    content = raw.get("content")
    if not isinstance(content, str) or not content.strip():
        raise _invalid("parts.content must be non-empty tagged HTML")
    behaviour = raw.get("behaviour") or ""
    check_behaviour(behaviour)
    data_raw = raw.get("data") or {}
    if not isinstance(data_raw, dict):
        raise _invalid("parts.data must map dataset names to JSON")
    if len(data_raw) > MAX_DATASETS:
        raise _invalid(f"at most {MAX_DATASETS} datasets")
    data = {check_dataset_name(name): canonical_value(check_dataset(name, value)) for name, value in data_raw.items()}
    parts = Parts(
        design=check_design(raw.get("design")),
        behaviour=behaviour,
        content=grammar.normalize(content),
        data=data,
    )
    check_sizes(parts)
    return parts


def manifest_of(parts: Parts, output_sha256: str) -> dict[str, Any]:
    hashes = parts.hashes()
    return {
        "schema": SCHEMA,
        "compiler": COMPILER,
        "design": hashes["design"],
        "behaviour": hashes["behaviour"],
        "content": hashes["content"],
        "data": hashes["data"],
        "design_system": parts.design.get("system"),
        "output_sha256": output_sha256,
    }


def _script_json(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def table_of(value: Any) -> tuple[list[str], list[list[Any]]] | None:
    if not isinstance(value, list) or not value or not all(isinstance(row, dict) for row in value):
        return None
    columns: list[str] = []
    for row in value:
        for key in row:
            if key not in columns:
                columns.append(str(key))
    rows = [[row.get(column) for column in columns] for row in value]
    return columns, rows


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _table_html(columns: list[str], rows: list[list[Any]]) -> str:
    head = "".join(f"<th>{html.escape(column)}</th>" for column in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(_cell(cell))}</td>" for cell in row) + "</tr>"
        for row in rows[:TABLE_ROW_LIMIT]
    )
    note = f"<caption>First {TABLE_ROW_LIMIT} of {len(rows)} rows</caption>" if len(rows) > TABLE_ROW_LIMIT else ""
    return f"<table>{note}<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _with_fallbacks(content: str, data: dict[str, Any]) -> str:
    root = grammar.parse(content)
    out: list[str] = []

    def emit(node: grammar.Node) -> None:
        if isinstance(node, grammar.Text):
            out.append(html.escape(node.value, quote=False))
            return
        attrs = "".join(grammar._attr(key, value) for key, value in node.attrs)
        out.append(f"<{node.tag}{attrs}>")
        if node.tag in grammar.VOID_TAGS:
            return
        name = node.get("data") if node.tag in grammar.COMPONENT_TAGS else None
        table = table_of(data.get(name)) if name else None
        if table is not None and node.tag != "agnes-chart":
            out.append(_table_html(*table))
        for child in node.children:
            emit(child)
        out.append(f"</{node.tag}>")
        if table is not None and node.tag == "agnes-chart":
            label = node.get("label") or name or "chart"
            out.append(
                f'<details class="agnes-dataset-table" data-agnes-for="{html.escape(node.get("id") or "", quote=True)}">'
                f"<summary>{html.escape(str(label))}: data table</summary>{_table_html(*table)}</details>"
            )

    for child in root.children:
        emit(child)
    return "".join(out)


@dataclass(frozen=True)
class ResolvedDesign:
    css: str
    fonts: str
    chart_library: bool


def resolve_design(design: dict[str, Any], design_systems: Any, store: Any) -> ResolvedDesign:
    from src.artifacts.designkit import bundle_css, font_links
    from src.artifacts.errors import DesignSystemInvalid, NotFound
    from src.artifacts.page_design import load_version, token_sets
    from src.artifacts.page_settings import DESIGN_REF_RE

    bundle = design.get("bundle")
    system = design.get("system")
    if system:
        match = DESIGN_REF_RE.fullmatch(system)
        if match is None or design_systems is None:
            raise DesignSystemInvalid(f"{system} is not a usable design system reference")
        try:
            _, _, bundle = load_version(design_systems, store, match.group("id"), int(match.group("number")))
        except NotFound as exc:
            raise DesignSystemInvalid(f"{system} is not available: {exc.message}") from exc
    css_parts: list[str] = []
    fonts = ""
    chart = False
    if isinstance(bundle, dict):
        try:
            base, dark = token_sets(bundle)
            css_parts.append(bundle_css(bundle, base, dark))
        except (ValueError, KeyError, TypeError) as exc:
            raise DesignSystemInvalid("the design bundle cannot be applied to a page") from exc
        fonts = font_links(bundle)
        chart = (bundle.get("charts") or {}).get("library") == "chart.js"
    if design.get("css"):
        css_parts.append(str(design["css"]))
    return ResolvedDesign(css="\n".join(css_parts), fonts=fonts, chart_library=chart)


def compile_html(parts: Parts, title: str, design: ResolvedDesign) -> str:
    root = grammar.parse(parts.content)
    used = grammar.components(root)
    needs_chart = design.chart_library or any(element.tag == "agnes-chart" for element in used)
    body = _with_fallbacks(parts.content, parts.data)
    datasets = "\n".join(
        f'<script type="application/json" data-agnes-dataset="{name}">{_script_json(parts.data[name])}</script>'
        for name in sorted(parts.data)
    )
    libraries: list[str] = []
    if needs_chart:
        libraries.append(f'<script src="{STATIC_BASE}/chart.umd.min.js"></script>')
    if used:
        libraries.append(f'<script src="{STATIC_BASE}/agnes-components.js"></script>')
    behaviour = f'<script data-agnes-part="behaviour">\n{parts.behaviour}\n</script>' if parts.behaviour.strip() else ""
    head_fonts = f"{design.fonts}\n" if design.fonts else ""
    pieces = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta name="generator" content="{COMPILER}">',
        f"<title>{html.escape(title, quote=False)}</title>",
        f'{head_fonts}<style data-agnes-part="base">\n{BASE_CSS}\n</style>',
        f'<style data-agnes-part="design">\n{design.css}\n</style>',
        "</head>",
        "<body>",
        f'<main data-agnes-part="content">\n{body}\n</main>',
        datasets,
        f'<script data-agnes-part="runtime">{RUNTIME_JS}</script>',
        *libraries,
        behaviour,
        "</body>",
        "</html>",
    ]
    return "\n".join(piece for piece in pieces if piece) + "\n"


def generated_headings(parts: Parts) -> tuple[int, int]:
    has_heading = any(element.tag == "h1" for element in grammar.walk(grammar.parse(parts.content)))
    return (0 if has_heading else 1), (1 + len(parts.data) if parts.data else 0)


def reading_markdown(parts: Parts, title: str) -> str:
    from src.artifacts.export_markdown import markdown_of_html

    leading, _ = generated_headings(parts)
    heading = f"<h1>{html.escape(title)}</h1>" if leading else ""
    page = f"<html><body>{heading}{_with_fallbacks(parts.content, parts.data)}</body></html>"
    body = markdown_of_html(page) or f"# {title}\n"
    if not parts.data:
        return body
    lines = [body.rstrip("\n"), "", "## Datasets", ""]
    for name in sorted(parts.data):
        text, note = _dataset_excerpt(parts.data[name])
        lines.extend([f"### {name}", "", "```json", text, "```", ""])
        if note:
            lines.extend([note, ""])
    return "\n".join(lines)


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _dataset_excerpt(value: Any) -> tuple[str, str | None]:
    text = _compact(value)
    if len(text) <= READING_DATASET_CHARS:
        return text, None
    if not isinstance(value, list):
        return "null", "The dataset is too large to repeat here; read it with artifact_part_read."
    rows: list[str] = []
    used = 2
    for row in value:
        piece = _compact(row)
        if used + len(piece) + 1 > READING_DATASET_CHARS:
            break
        rows.append(piece)
        used += len(piece) + 1
    note = f"The first {len(rows)} of {len(value)} rows; read the whole dataset with artifact_part_read."
    return "[" + ",".join(rows) + "]", note


def strip_css_comments(css: str) -> str:
    out: list[str] = []
    at = 0
    while True:
        start = css.find("/*", at)
        if start < 0:
            out.append(css[at:])
            break
        out.append(css[at:start])
        end = css.find("*/", start + 2)
        if end < 0:
            break
        at = end + 2
    return "".join(out)


def referenced_ids(design_css: str, behaviour: str) -> set[str]:
    found: set[str] = set()
    for pattern in _ID_REF_RES:
        found.update(match.group(2) for match in pattern.finditer(behaviour))
    css = _CSS_BLOCK_RE.sub("{}", strip_css_comments(design_css))
    found.update(match.group(1) for match in _CSS_ID_RE.finditer(css))
    return found


def referenced_datasets(behaviour: str) -> set[str]:
    return {match.group(2) for match in _DATASET_CALL_RE.finditer(behaviour)}


def referenced_components(behaviour: str) -> set[str]:
    return {match.group(2) for match in _COMPONENT_REF_RE.finditer(behaviour)}


def css_classes(design_css: str) -> set[str]:
    css = _CSS_BLOCK_RE.sub("{}", strip_css_comments(design_css))
    return {match.group(1) for match in _CSS_CLASS_RE.finditer(css)}


def schema_of(value: Any) -> Any:
    table = table_of(value)
    if table is not None:
        return {"columns": sorted(table[0])}
    return {"type": "list" if isinstance(value, list) else type(value).__name__}
