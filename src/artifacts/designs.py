"""Design-system bundle validation.

A design system's *bundle* -- DTCG token document, role aliases, component
library, chart/diagram library choice and Google Fonts links -- is validated
and normalised in one pass by :func:`validate_bundle`. Every rule below is
one branch of the spec's *Bundle* section; fatal findings are collected per
section rather than raised one at a time, so a caller sees everything wrong
with a submission in a single 422 (the token document is the exception,
because nothing downstream -- roles above all -- can be judged against a
document that did not parse).

Ported from KBC Artifact Hub v0.20 (padak/kbc_ai_artifact) src/designs.py,
the ``validate_bundle`` function, its constants and ``BundleError`` only --
the Hub's Keboola-Storage-backed ``DesignSystemStore``/``DesignSystemMeta``/
``DesignSystemVersion`` are out of scope for Task 4 (Artifacts' PG-only
persistence for design systems is a later task). ``Settings`` is replaced by
:class:`DesignLimits`, a pure dataclass with the fourteen
``artifacts.design_systems.*`` keys (see
``app.instance_config.artifacts_limits()``), and one new rule is added
that the Hub never needed: component ``html``/``css`` must not carry
executable content (``<script>``, an ``on*=`` handler, a ``javascript:``
URL, an embeddable frame, or a CSS ``expression()``) -- Artifacts'
starter/style-guide documents are served in a sandboxed iframe (Task 7), but
this is checked defensively at submit time too, exactly like the existing
``</style`` breakout check.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from src.artifacts.tokens import (
    EMITTED_TYPES,
    TokenError,
    TokenLimits,
    TokenSet,
    TokenValidationError,
    alias_target,
    is_alias,
    validate_document,
)

__all__ = [
    "CHART_LIBRARIES",
    "DIAGRAM_LIBRARIES",
    "ID_PREFIX",
    "ROLE_TYPES",
    "SLUG_RE",
    "BundleError",
    "DesignLimits",
    "validate_bundle",
]

#: A slug is chosen by the owner and must never collide with a ``ds_``-shaped
#: id; the same pattern names a component inside a bundle.
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
#: Every design-system id starts with this, and no slug can (the slug pattern
#: has no ``_``), so a ``{ref}`` is classified by syntax alone.
ID_PREFIX = "ds_"

#: Role -> the token type it must point at. ``chart_palette`` is the one
#: list-valued role; every entry in it is a ``color``.
ROLE_TYPES: dict[str, str] = {
    "background": "color",
    "surface": "color",
    "text": "color",
    "muted": "color",
    "border": "color",
    "accent": "color",
    "on_accent": "color",
    "font_body": "fontFamily",
    "font_heading": "fontFamily",
    "font_mono": "fontFamily",
    "radius": "dimension",
    "chart_palette": "color",
}
#: A closing ``</style`` inside a component's css. The starter splices css
#: verbatim into one ``<style>`` block, so this would end the block early and
#: let whatever follows render as markup -- rejected at submit time, where the
#: author can still fix it, rather than escaped at render time in one of the
#: several places the css is emitted.
STYLE_CLOSE_RE = re.compile(r"</\s*style", re.IGNORECASE)
#: Executable-content patterns refused in a component's html/css (new rule,
#: not in the Hub -- see module docstring). Every branch here is a plain
#: literal with no quantifier, so none can backtrack.
_EXECUTABLE_LITERAL_RE = re.compile(r"(?i)<script|javascript:|<iframe|<object|<embed|expression\(")
#: Maximal runs of word characters, used by :func:`_has_event_handler_attr`
#: in place of the old alternation branch's `on\w+\s*=`: that branch went
#: quadratic on many "on" occurrences with no trailing `=`, because `\w+`
#: (unlike a fixed literal or `[^>]`) can span right over later "on"
#: occurrences too, so every one of them retried its own scan to the end of
#: the text before the whole match attempt failed. `\w+` alone has no
#: adjacent quantifier to backtrack against, so `finditer` over it is linear;
#: the `\s*=` tail and the "on" check are then done with plain string
#: operations once per run, and runs partition the text, so the total stays
#: linear. The size cap (`max_component_bytes`) is checked AFTER this runs,
#: not before.
_WORD_RUN_RE = re.compile(r"\w+")


def _event_handler_follows(text: str, end: int) -> bool:
    """Whether ``text[end:]`` is ``\\s*=`` -- optional whitespace then '='."""
    i = end
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    return i < n and text[i] == "="


def _has_event_handler_attr(text: str) -> bool:
    """Whether ``text`` contains an ``on<word-chars><ws>=`` shape
    (``onclick=``, ``onerror=``, ...), same semantics as the old
    ``on\\w+\\s*=`` branch: "on" needs at least one more word character
    after it (so "on=" alone does not count), and the word run it starts
    needs at least one more character than "on" itself (the ``end - start >=
    3`` check), matching ``\\w+``'s one-or-more.
    """
    for run in _WORD_RUN_RE.finditer(text):
        start, end = run.span()
        if end - start >= 3 and "on" in text[start : end - 1].lower() and _event_handler_follows(text, end):
            return True
    return False


def _is_executable(text: str) -> bool:
    return bool(_EXECUTABLE_LITERAL_RE.search(text)) or _has_event_handler_attr(text)


CHART_LIBRARIES = ("chart.js", "inline-svg", "none")
DIAGRAM_LIBRARIES = ("mermaid", "none")


class BundleError(ValueError):
    """Every fatal finding of one bundle validation pass, in document order.

    ``findings`` is what the route answers 422 with: JSON Pointers into the
    request body, so an agent can fix the exact field it got wrong. A finding
    raised by the executable-content rule additionally carries a ``code``
    key (``"component_executable"``) so a caller can distinguish it
    programmatically from every other, purely descriptive finding.
    """

    def __init__(self, findings: list[dict[str, str]]) -> None:
        super().__init__(f"{len(findings)} bundle finding(s)")
        self.findings = findings


@dataclass
class DesignLimits:
    """Pure limits a bundle is validated against (spec §12, plan Task 1).

    Mirrors the Hub's ``Settings.ds_*`` fields and ``token_limits()``, but
    carries only the design-system-relevant subset as its own dataclass --
    no HTTP/env/Keboola-project concerns leak in here.
    """

    max_bundle_bytes: int
    max_per_owner: int
    max_versions: int
    max_versions_per_day: int
    max_tokens: int
    max_token_depth: int
    max_alias_depth: int
    max_components: int
    max_component_bytes: int
    max_guidance_bytes: int
    max_palette: int
    max_description_chars: int
    max_font_links: int
    font_hosts: tuple[str, ...]

    @classmethod
    def from_config(cls, cfg: dict) -> DesignLimits:
        """Build from ``artifacts_limits()["design_systems"]``."""
        return cls(
            max_bundle_bytes=int(cfg["max_bundle_bytes"]),
            max_per_owner=int(cfg["max_per_owner"]),
            max_versions=int(cfg["max_versions"]),
            max_versions_per_day=int(cfg["max_versions_per_day"]),
            max_tokens=int(cfg["max_tokens"]),
            max_token_depth=int(cfg["max_token_depth"]),
            max_alias_depth=int(cfg["max_alias_depth"]),
            max_components=int(cfg["max_components"]),
            max_component_bytes=int(cfg["max_component_bytes"]),
            max_guidance_bytes=int(cfg["max_guidance_bytes"]),
            max_palette=int(cfg["max_palette"]),
            max_description_chars=int(cfg["max_description_chars"]),
            max_font_links=int(cfg["max_font_links"]),
            font_hosts=tuple(cfg["font_hosts"]),
        )

    def token_limits(self) -> TokenLimits:
        return TokenLimits(
            max_depth=self.max_token_depth,
            max_tokens=self.max_tokens,
            max_alias_depth=self.max_alias_depth,
        )


#: The bundled, self-hosted design-system font stylesheet (see
#: ``app/web/static/artifacts/fonts/fonts.css``), always accepted as a
#: ``fonts[].href`` regardless of ``font_hosts`` -- it is Agnes's own byte on
#: the reader host, not an external font provider, so the host allowlist
#: (which exists to bound what a THIRD PARTY may see on every request) does
#: not apply to it.
BUNDLED_FONTS_HREF = "/_static/fonts/fonts.css"


def _f(path: str, message: str) -> dict[str, str]:
    return {"path": path, "message": message}


def _executable_finding(path: str, what: str) -> dict[str, str]:
    return {"path": path, "message": f"{what} may not contain executable content", "code": "component_executable"}


def _text(value: Any, path: str, *, max_chars: int, required: bool, findings: list[dict[str, str]]) -> str:
    """Trim one optional/required free-text field, recording its findings."""
    if value is None:
        if required:
            findings.append(_f(path, "required"))
        return ""
    if not isinstance(value, str):
        findings.append(_f(path, "must be a string"))
        return ""
    value = value.strip()
    if required and not value:
        findings.append(_f(path, "required, non-empty"))
    if len(value) > max_chars:
        findings.append(_f(path, f"longer than {max_chars} characters"))
    return value


def _check_role(
    role: str,
    ref: Any,
    base: TokenSet | None,
    dark: TokenSet | None,
    path: str,
    findings: list[dict[str, str]],
) -> None:
    """Type-check one role alias in every effective mode.

    A role is checked against the dark set as well as the base: a dark
    override may not change a token's type, but it may replace a token the
    base never had, and a template that reads ``accent`` must get a color in
    both looks or not at all.
    """
    if not is_alias(ref):
        findings.append(_f(path, "must be a {path.to.token} alias"))
        return
    want = ROLE_TYPES[role]
    for tokenset in (base, dark):
        if tokenset is None:
            continue
        target = alias_target(ref)
        tok = tokenset.tokens.get(target)
        dotted = ".".join(target)
        if tok is None:
            findings.append(_f(path, f"unknown token '{dotted}'"))
            return
        if tok.type not in EMITTED_TYPES:
            findings.append(_f(path, f"token {'.'.join(tok.path)} has type '{tok.type}', which is not emitted"))
            return
        if tok.type != want:
            findings.append(_f(path, f"role requires a {want} token, {'.'.join(tok.path)} is {tok.type}"))
            return


def _declared_font_families(roles: dict, base: TokenSet | None) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if base is None:
        return found
    for label, role in (("heading", "font_heading"), ("body", "font_body")):
        ref = roles.get(role)
        if not isinstance(ref, str) or not is_alias(ref):
            continue
        try:
            value = base.resolved(alias_target(ref)).value
        except (TokenError, KeyError, ValueError, RecursionError):
            continue
        first = value[0] if isinstance(value, list) and value else value
        if isinstance(first, str):
            name = first.split(",")[0].strip().strip("'\"")
            if name:
                found.append((label, name))
    return found


def _external_font_message(href: str, declared: list[tuple[str, str]]) -> str:
    from src.artifacts.page_settings import bundled_family_names

    host = urlsplit(href).hostname
    bundled = {name.casefold() for name in bundled_family_names()}
    prefix = f"{host} is never loaded on a published page or in the preview"
    advice = (
        f"use {BUNDLED_FONTS_HREF} for bundled fonts; Markdown pages fall back to Inter, "
        "HTML artifacts to the next family in the font stack"
    )
    if not declared:
        return f"{prefix}; {advice}"
    notes = ", ".join(
        f"the {label} font {name} is {'bundled' if name.casefold() in bundled else 'not bundled'}"
        for label, name in declared
    )
    return f"{prefix}; {notes}; {advice}"


def validate_bundle(raw: Any, *, limits: DesignLimits) -> tuple[dict, list[dict[str, str]]]:
    """Validate and normalise a submitted bundle. Returns ``(bundle, warnings)``."""
    findings: list[dict[str, str]] = []
    if not isinstance(raw, dict):
        raise BundleError([_f("/bundle", "must be an object")])
    out: dict[str, Any] = {}

    # tokens + modes -------------------------------------------------------
    tokens = raw.get("tokens")
    modes = raw.get("modes") or {}
    if not isinstance(tokens, dict) or not tokens:
        findings.append(_f("/bundle/tokens", "required, non-empty DTCG object"))
    if not isinstance(modes, dict):
        findings.append(_f("/bundle/modes", "must be an object"))
        modes = {}
    for name in modes:
        if name != "dark":
            findings.append(_f(f"/bundle/modes/{name}", "only a 'dark' mode is supported"))
    dark_doc = modes.get("dark") if isinstance(modes.get("dark"), dict) else None
    base: TokenSet | None = None
    dark: TokenSet | None = None
    warnings: list[dict[str, str]] = []
    if isinstance(tokens, dict) and tokens and not findings:
        try:
            base, dark, warnings = validate_document(tokens, dark_doc, limits=limits.token_limits())
        except TokenValidationError as exc:
            # src.artifacts.tokens points at "/tokens/..."; the bundle sits
            # one level deeper in the request body, so re-point rather than
            # invent.
            findings.extend(_f("/bundle" + f["path"], f["message"]) for f in exc.findings)
    if findings:
        raise BundleError(findings)
    out["tokens"] = tokens
    out["modes"] = {"dark": dark_doc} if dark_doc is not None else {}

    # roles ------------------------------------------------------------
    roles = raw.get("roles") or {}
    if not isinstance(roles, dict):
        findings.append(_f("/bundle/roles", "must be an object"))
        roles = {}
    for role, ref in roles.items():
        path = f"/bundle/roles/{role}"
        if role not in ROLE_TYPES:
            findings.append(_f(path, "unknown role"))
        elif role == "chart_palette":
            if not isinstance(ref, list) or not 1 <= len(ref) <= limits.max_palette:
                findings.append(_f(path, f"must be a list of 1 to {limits.max_palette} color aliases"))
            else:
                for i, item in enumerate(ref):
                    _check_role(role, item, base, dark, f"{path}/{i}", findings)
        else:
            _check_role(role, ref, base, dark, path, findings)
    out["roles"] = roles

    # guidance -------------------------------------------------------------
    guidance = raw.get("guidance")
    if not isinstance(guidance, str) or not guidance.strip():
        findings.append(_f("/bundle/guidance", "required, non-empty Markdown"))
        guidance = ""
    guidance = guidance.strip()
    if len(guidance.encode("utf-8")) > limits.max_guidance_bytes:
        findings.append(_f("/bundle/guidance", f"longer than {limits.max_guidance_bytes} bytes"))
    out["guidance"] = guidance

    # components -----------------------------------------------------------
    comps = raw.get("components") or []
    if not isinstance(comps, list):
        findings.append(_f("/bundle/components", "must be a list"))
        comps = []
    if len(comps) > limits.max_components:
        findings.append(_f("/bundle/components", f"more than {limits.max_components} components"))
    seen: set[str] = set()
    norm_comps: list[dict[str, str]] = []
    for i, comp in enumerate(comps):
        p = f"/bundle/components/{i}"
        if not isinstance(comp, dict):
            findings.append(_f(p, "must be an object"))
            continue
        name = comp.get("name")
        if not isinstance(name, str) or not SLUG_RE.match(name):
            findings.append(_f(f"{p}/name", "must match ^[a-z0-9][a-z0-9-]{1,39}$"))
            name = ""
        elif name in seen:
            findings.append(_f(f"{p}/name", "duplicate component name"))
        seen.add(name)
        html_ = comp.get("html")
        if not isinstance(html_, str) or not html_.strip():
            findings.append(_f(f"{p}/html", "required, non-empty"))
            html_ = ""
        elif _is_executable(html_):
            findings.append(_executable_finding(f"{p}/html", "html"))
        css = comp.get("css") or ""
        if not isinstance(css, str):
            findings.append(_f(f"{p}/css", "must be a string"))
            css = ""
        elif STYLE_CLOSE_RE.search(css):
            findings.append(_f(f"{p}/css", "css may not contain '</style'"))
        elif _is_executable(css):
            findings.append(_executable_finding(f"{p}/css", "css"))
        if len(html_.encode("utf-8")) + len(css.encode("utf-8")) > limits.max_component_bytes:
            findings.append(_f(p, f"html + css exceed {limits.max_component_bytes} bytes"))
        norm_comps.append(
            {
                "name": name,
                "description": _text(
                    comp.get("description"),
                    f"{p}/description",
                    max_chars=limits.max_description_chars,
                    required=False,
                    findings=findings,
                ),
                "when_to_use": _text(
                    comp.get("when_to_use"),
                    f"{p}/when_to_use",
                    max_chars=limits.max_description_chars,
                    required=False,
                    findings=findings,
                ),
                "html": html_,
                "css": css,
            }
        )
    out["components"] = norm_comps

    # charts / diagrams ----------------------------------------------------
    for key, allowed in (("charts", CHART_LIBRARIES), ("diagrams", DIAGRAM_LIBRARIES)):
        section = raw.get(key) or {}
        if not isinstance(section, dict):
            findings.append(_f(f"/bundle/{key}", "must be an object"))
            section = {}
        lib = section.get("library", "none")
        if lib not in allowed:
            findings.append(_f(f"/bundle/{key}/library", "must be one of " + ", ".join(allowed)))
        out[key] = {
            "library": lib,
            "notes": _text(
                section.get("notes"),
                f"/bundle/{key}/notes",
                max_chars=limits.max_description_chars,
                required=False,
                findings=findings,
            ),
        }

    # fonts ----------------------------------------------------------------
    fonts = raw.get("fonts") or []
    if not isinstance(fonts, list):
        findings.append(_f("/bundle/fonts", "must be a list"))
        fonts = []
    if len(fonts) > limits.max_font_links:
        findings.append(_f("/bundle/fonts", f"more than {limits.max_font_links} font links"))
    norm_fonts: list[dict[str, str]] = []
    for i, item in enumerate(fonts):
        p = f"/bundle/fonts/{i}/href"
        href = item.get("href") if isinstance(item, dict) else None
        if href == BUNDLED_FONTS_HREF:
            norm_fonts.append({"href": href})
            continue
        parts = urlsplit(href) if isinstance(href, str) else None
        if parts is None or parts.scheme != "https":
            findings.append(_f(p, "must be an https URL"))
        elif parts.hostname not in limits.font_hosts:
            findings.append(_f(p, "host must be one of " + ", ".join(limits.font_hosts)))
        else:
            norm_fonts.append({"href": str(href)})
            warnings.append(
                {"path": p, "message": _external_font_message(str(href), _declared_font_families(roles, base))}
            )
    out["fonts"] = norm_fonts

    if findings:
        raise BundleError(findings)
    # Measured after normalisation, so what is checked is exactly what will be
    # persisted -- not the (possibly much larger) raw request body.
    size = len(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    if size > limits.max_bundle_bytes:
        raise BundleError([_f("/bundle", f"bundle exceeds {limits.max_bundle_bytes} bytes after normalisation")])
    return out, warnings
