from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from src.artifacts.asset_refs import MediaLookup
from src.artifacts.builder import BuiltDocument, design_header_of, render_markdown
from src.artifacts.errors import DesignSystemInvalid, DesignSystemUnavailable, NotFound
from src.artifacts.page_settings import DESIGN_REF_RE, page_family_key
from src.artifacts.tokens import TokenError, TokenSet, alias_target, concrete_value, is_alias, validate_document

_NUM = r"[0-9]{1,3}(?:\.[0-9]+)?%?"
_ALPHA = r"(?:[01](?:\.[0-9]+)?|\.[0-9]+|[0-9]{1,3}%)"
_FUNC = r"(?:rgba?|hsla?)"
COLOR_RE = re.compile(
    r"^(?:"
    r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
    rf"|{_FUNC}\(\s*{_NUM}(?:\s*,\s*{_NUM}){{2}}(?:\s*,\s*{_ALPHA})?\s*\)"
    rf"|{_FUNC}\(\s*{_NUM}(?:\s+{_NUM}){{2}}(?:\s*/\s*{_ALPHA})?\s*\)"
    r")$"
)

_ROLE_VARS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("background", ("--bg",)),
    ("text", ("--fg",)),
    ("accent", ("--accent",)),
    ("border", ("--border", "--quote-border")),
    ("muted", ("--muted",)),
    ("surface", ("--subtle-bg", "--table-header-bg")),
)

_TEMPLATE_LIGHT: dict[str, str] = {
    "--bg": "#ffffff",
    "--fg": "#1f2328",
    "--muted": "#656d76",
    "--border": "#d0d7de",
    "--subtle-bg": "#f6f8fa",
    "--accent": "#0969da",
    "--quote-border": "#d0d7de",
    "--table-header-bg": "#f6f8fa",
    "--table-hover-bg": "#f0f3f6",
    "--shadow": "rgba(31, 35, 40, 0.08)",
}

_TEMPLATE_DARK: dict[str, str] = {
    "--bg": "#0d1117",
    "--fg": "#e6edf3",
    "--muted": "#9198a1",
    "--border": "#30363d",
    "--subtle-bg": "#161b22",
    "--accent": "#4493f8",
    "--quote-border": "#3d444d",
    "--table-header-bg": "#161b22",
    "--table-hover-bg": "#1c2128",
    "--shadow": "rgba(0, 0, 0, 0.4)",
}

_FONT_ROLES = (("heading", "font_heading"), ("body", "font_body"))


@dataclass(frozen=True)
class PageDesign:
    ref: str
    name: str
    style: str
    fonts: dict[str, str]


def load_version(design_systems: Any, store: Any, ref: str, number: int | None) -> tuple[dict, dict, dict]:
    meta = design_systems.get(ref)
    if meta is None:
        raise NotFound("no such design system")
    selected = number if number is not None else meta.get("head_version")
    if selected is None:
        raise NotFound("this design system has no version")
    version = design_systems.get_version(meta["id"], int(selected))
    if version is None:
        raise NotFound(f"no such design-system version: v{selected}")
    raw = store.get_bytes(version["bundle_key"])
    if raw is None:
        raise NotFound("the stored bundle is missing from the object store")
    return meta, version, json.loads(raw.decode("utf-8"))


def token_sets(bundle: dict) -> tuple[TokenSet, TokenSet | None]:
    from app.instance_config import artifacts_limits
    from src.artifacts.designs import DesignLimits

    limits = DesignLimits.from_config(artifacts_limits()["design_systems"])
    modes = bundle.get("modes") or {}
    base, dark, _warnings = validate_document(
        bundle.get("tokens") or {}, modes.get("dark"), limits=limits.token_limits()
    )
    return base, dark


FALLBACK_FLAG = "--agnes-design-fallback"
FALLBACK_LAYER = "agnes-design-fallback"
_FALLBACK_EXTRA: tuple[tuple[str, str], ...] = (
    ("--color-bg-surface", "var(--color-bg-card)"),
    ("--color-accent-default", "var(--color-brand-primary)"),
    ("--color-accent-on", "var(--color-brand-on-primary)"),
    ("--color-accent-soft", "var(--color-bg-subtle)"),
    ("--color-border-strong", "var(--color-text-secondary)"),
    ("--color-text-faint", "var(--color-text-secondary)"),
    ("--size-lead", "var(--size-h3)"),
    ("--layout-measure", "72ch"),
    ("--layout-toc", "16rem"),
    ("--layout-wide", "1100px"),
)


def fallback_css(bundle: dict, mode: str) -> str:
    from src.artifacts.designkit import role_css_vars
    from src.artifacts.tokens import to_css

    base, dark = token_sets(bundle)
    sheet = to_css(base, dark, mode="light" if mode == "dark" and dark is None else mode)  # type: ignore[arg-type]
    extra = [f"{name}:{value}" for name, value in _FALLBACK_EXTRA if f"{name}:" not in sheet]
    extra.append(f"{FALLBACK_FLAG}:1")
    body = "\n".join(part for part in (sheet, role_css_vars(bundle, base), ":root{" + ";".join(extra) + "}") if part)
    body += "\n:where(body){background:var(--ds-background);color:var(--ds-text);font-family:var(--ds-font-body)}"
    return f"@layer {FALLBACK_LAYER} {{\n{body}\n}}\n"


def _colour(bundle: dict, tokens: TokenSet, role: str) -> str | None:
    ref = (bundle.get("roles") or {}).get(role)
    if not isinstance(ref, str) or not is_alias(ref):
        return None
    try:
        value = concrete_value(tokens, alias_target(ref))
    except (TokenError, KeyError, ValueError, RecursionError):
        return None
    value = " ".join(str(value).split())
    return value if COLOR_RE.fullmatch(value) else None


def _palette(bundle: dict, tokens: TokenSet, fallback: dict[str, str]) -> dict[str, str]:
    palette = dict(fallback)
    for role, variables in _ROLE_VARS:
        value = _colour(bundle, tokens, role)
        if value is not None:
            for variable in variables:
                palette[variable] = value
    return palette


def _declarations(palette: dict[str, str]) -> str:
    return ";".join(f"{name}:{value}" for name, value in palette.items())


def page_fonts(bundle: dict, tokens: TokenSet) -> dict[str, str]:
    found: dict[str, str] = {}
    for part, role in _FONT_ROLES:
        ref = (bundle.get("roles") or {}).get(role)
        if not isinstance(ref, str) or not is_alias(ref):
            continue
        try:
            value = tokens.resolved(alias_target(ref)).value
        except (TokenError, KeyError, ValueError, RecursionError):
            value = None
        first = value[0] if isinstance(value, list) and value else value
        if isinstance(first, str):
            key = page_family_key(first.split(",")[0].strip().strip("'\""))
            if key is not None:
                found[part] = key
    return found


def _style(bundle: dict, base: TokenSet, dark: TokenSet | None) -> str:
    light = _palette(bundle, base, _TEMPLATE_LIGHT)
    if dark is None:
        return f'<style id="agnes-design">\n:root{{color-scheme:light;{_declarations(light)}}}\n</style>'
    night = _palette(bundle, dark, _TEMPLATE_DARK)
    return (
        '<style id="agnes-design">\n'
        f":root{{color-scheme:light dark;{_declarations(light)}}}\n"
        f"@media (prefers-color-scheme:dark){{:root{{{_declarations(night)}}}}}\n"
        "</style>"
    )


def load_page_design(ref: str, design_systems: Any, store: Any) -> PageDesign:
    match = DESIGN_REF_RE.fullmatch(ref)
    if match is None:
        raise DesignSystemInvalid(f"{ref!r} is not a ds_<id>@<version> reference")
    try:
        meta, version, bundle = load_version(design_systems, store, match.group("id"), int(match.group("number")))
        base, dark = token_sets(bundle)
    except NotFound as exc:
        raise DesignSystemInvalid(f"{ref} is not available: {exc.message}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise DesignSystemInvalid(f"{ref} cannot be applied to a page") from exc
    return PageDesign(
        ref=f"{meta['id']}@{version['number']}",
        name=str(meta.get("name") or meta["id"]),
        style=_style(bundle, base, dark),
        fonts=page_fonts(bundle, base),
    )


def render_page(
    markdown: str,
    title: str | None,
    *,
    design_systems: Any,
    store: Any,
    web_editor: bool = True,
    fallback_design_ref: str | None = None,
    media: MediaLookup | None,
) -> BuiltDocument:
    design = None
    if web_editor:
        header = design_header_of(markdown)
        if header.kind == "absent" and fallback_design_ref and design_systems is not None and store is not None:
            design = load_page_design(fallback_design_ref, design_systems, store)
        if header.kind == "replace" and header.ref is not None:
            if design_systems is None or store is None:
                raise DesignSystemUnavailable(
                    "the design systems cannot be read right now, so this page cannot be rendered",
                    hint="try again shortly",
                )
            design = load_page_design(header.ref, design_systems, store)
    return render_markdown(markdown, title, web_editor=web_editor, design=design, media=media)
