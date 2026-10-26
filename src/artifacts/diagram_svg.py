from __future__ import annotations

import logging
import math
import re
import secrets
from collections.abc import Callable
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]

log = logging.getLogger(__name__)

SVG_NS = "http://www.w3.org/2000/svg"
MAX_BYTES = 60_000
MAX_ELEMENTS = 1500
MAX_DEPTH = 12
MAX_PATH_BYTES = 8192
MAX_ROOT_SIZE = 4000
MAX_COORDINATE = 100000
MAX_CAPTION_CHARS = 200
MAX_TEXT_CHARS = 500
_WS = " \t\r\n"

ELEMENTS = frozenset(
    {
        "svg",
        "g",
        "defs",
        "title",
        "desc",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "marker",
    }
)
TEXT_ELEMENTS = frozenset({"text", "tspan"})
PLAIN_TEXT_ELEMENTS = frozenset({"title", "desc"})

_NUM = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)"
_NUMBER = re.compile(_NUM, re.ASCII)
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,29}", re.ASCII)
_URL_REF = re.compile(r"url\(#([A-Za-z][A-Za-z0-9_-]{0,29})\)", re.ASCII)
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", re.ASCII)
_FONT_FAMILY = re.compile(r"[A-Za-z0-9 ,'\"\-]{1,100}", re.ASCII)
_FONT_SIZE = re.compile(rf"({_NUM})(?:px)?", re.ASCII)
_ASPECT = re.compile(
    r"(?:none|x(?:Min|Mid|Max)Y(?:Min|Mid|Max))(?: (?:meet|slice))?",
    re.ASCII,
)
_FONT_WEIGHT = re.compile(r"normal|bold|bolder|lighter|[1-9]00", re.ASCII)
_LIST_ITEM = re.compile(rf"\s*({_NUM})(?:\s*,\s*|\s+|\s*$)", re.ASCII)
_PATH_TOKEN = re.compile(rf"\s*(?:([MmLlHhVvCcSsQqTtAaZz])|({_NUM}))\s*,?", re.ASCII)
_TRANSFORM = re.compile(r"\s*(translate|scale|rotate|matrix)\s*\(([^()]*)\)\s*,?", re.ASCII)
_PROLOGUE = re.compile(
    r'\A\s*<\?xml\s+version="1\.[0-9]"(?:\s+encoding="[A-Za-z0-9._-]+")?(?:\s+standalone="(?:yes|no)")?\s*\?>', re.ASCII
)
_FORBIDDEN_MARKUP = re.compile(r"<[!?]|xmlns:", re.IGNORECASE | re.ASCII)

_COLOR_NAMES = frozenset(
    [
        "black",
        "white",
        "gray",
        "grey",
        "silver",
        "red",
        "green",
        "blue",
        "yellow",
        "orange",
        "purple",
        "pink",
        "brown",
        "teal",
        "navy",
        "maroon",
        "olive",
        "lime",
        "aqua",
        "fuchsia",
        "cyan",
        "magenta",
        "gold",
        "coral",
        "salmon",
        "tomato",
        "crimson",
        "indigo",
        "violet",
        "khaki",
        "beige",
        "ivory",
        "lavender",
        "transparent",
        "none",
        "currentColor",
    ]
)
_BASELINES = frozenset(
    [
        "auto",
        "middle",
        "central",
        "hanging",
        "alphabetic",
        "text-before-edge",
        "text-after-edge",
        "mathematical",
        "ideographic",
    ]
)

TRANSFORM_ARGS = {"translate": (1, 2), "scale": (1, 2), "rotate": (1, 3), "matrix": (6, 6)}


class DiagramRejected(ValueError):
    parser_detail: str | None = None


def _reject(reason: str) -> DiagramRejected:
    return DiagramRejected(reason)


def _number(value: str) -> float | None:
    if not _NUMBER.fullmatch(value):
        return None
    number = float(value)
    if not math.isfinite(number) or abs(number) > MAX_COORDINATE:
        return None
    return number


def _numbers(value: str) -> list[float] | None:
    text = value.strip(_WS)
    if not text or len(text) > 2000:
        return None
    found: list[float] = []
    position = 0
    while position < len(text):
        match = _LIST_ITEM.match(text, position)
        if match is None:
            return None
        number = _number(match.group(1))
        if number is None:
            return None
        found.append(number)
        position = match.end()
    return found


def _is_number(value: str) -> bool:
    return _number(value.strip(_WS)) is not None


def _is_size(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and number >= 0


def _is_unit(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and 0 <= number <= 1


def _is_stroke_width(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and 0 <= number <= 100


def _is_paint(value: str) -> bool:
    text = value.strip(_WS)
    return bool(_HEX.fullmatch(text)) or text in _COLOR_NAMES


def _is_points(value: str) -> bool:
    found = _numbers(value)
    return found is not None and len(found) >= 2 and len(found) % 2 == 0


def _is_dasharray(value: str) -> bool:
    found = _numbers(value)
    return found is not None and 1 <= len(found) <= 8 and all(item >= 0.5 for item in found)


def _is_path(value: str) -> bool:
    if len(value.encode("utf-8")) > MAX_PATH_BYTES:
        return False
    text = value.strip(_WS)
    if not text:
        return False
    position = 0
    first = True
    while position < len(text):
        match = _PATH_TOKEN.match(text, position)
        if match is None:
            return False
        command, number = match.group(1), match.group(2)
        if first and (command is None or command not in "Mm"):
            return False
        first = False
        if number is not None and _number(number) is None:
            return False
        position = match.end()
    return True


def _is_transform(value: str) -> bool:
    text = value.strip(_WS)
    if not text or len(text) > 300:
        return False
    position = 0
    while position < len(text):
        match = _TRANSFORM.match(text, position)
        if match is None:
            return False
        args = _numbers(match.group(2))
        low, high = TRANSFORM_ARGS[match.group(1)]
        if args is None or not low <= len(args) <= high:
            return False
        position = match.end()
    return True


def _is_view_box(value: str) -> bool:
    found = _numbers(value)
    if found is None or len(found) != 4:
        return False
    return 1 <= found[2] <= MAX_ROOT_SIZE and 1 <= found[3] <= MAX_ROOT_SIZE


def _is_root_size(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and 1 <= number <= MAX_ROOT_SIZE


def _is_orient(value: str) -> bool:
    return value.strip(_WS) in ("auto", "auto-start-reverse") or _is_number(value)


def _is_font_size(value: str) -> bool:
    match = _FONT_SIZE.fullmatch(value.strip(_WS))
    if match is None:
        return False
    number = _number(match.group(1))
    return number is not None and 1 <= number <= 200


def _one_of(*allowed: str) -> Callable[[str], bool]:
    options = frozenset(allowed)
    return lambda value: value.strip(_WS) in options


ATTRIBUTES: dict[str, Callable[[str], bool]] = {
    "x": _is_number,
    "y": _is_number,
    "x1": _is_number,
    "y1": _is_number,
    "x2": _is_number,
    "y2": _is_number,
    "cx": _is_number,
    "cy": _is_number,
    "refX": _is_number,
    "refY": _is_number,
    "r": _is_size,
    "rx": _is_size,
    "ry": _is_size,
    "width": _is_size,
    "height": _is_size,
    "markerWidth": _is_size,
    "markerHeight": _is_size,
    "points": _is_points,
    "d": _is_path,
    "transform": _is_transform,
    "viewBox": _is_view_box,
    "fill": _is_paint,
    "stroke": _is_paint,
    "stroke-width": _is_stroke_width,
    "opacity": _is_unit,
    "fill-opacity": _is_unit,
    "stroke-opacity": _is_unit,
    "stroke-dasharray": _is_dasharray,
    "stroke-linecap": _one_of("butt", "round", "square"),
    "stroke-linejoin": _one_of("miter", "round", "bevel"),
    "font-family": lambda value: bool(_FONT_FAMILY.fullmatch(value.strip(_WS))),
    "font-size": _is_font_size,
    "font-weight": lambda value: bool(_FONT_WEIGHT.fullmatch(value.strip(_WS))),
    "text-anchor": _one_of("start", "middle", "end"),
    "dominant-baseline": lambda value: value.strip(_WS) in _BASELINES,
    "orient": _is_orient,
    "markerUnits": _one_of("strokeWidth", "userSpaceOnUse"),
    "preserveAspectRatio": lambda value: bool(_ASPECT.fullmatch(value.strip(_WS))),
    "font-style": _one_of("normal", "italic"),
    "fill-rule": _one_of("nonzero", "evenodd"),
    "clip-rule": _one_of("nonzero", "evenodd"),
    "letter-spacing": lambda value: _is_number(value) and -50 <= float(value.strip(_WS)) <= 50,
}
REFERENCES = frozenset({"marker-start", "marker-end"})


FORBIDDEN_RANGES = (
    (0x00, 0x1F),
    (0x7F, 0x9F),
    (0xAD, 0xAD),
    (0x600, 0x605),
    (0x61C, 0x61C),
    (0x6DD, 0x6DD),
    (0x70F, 0x70F),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0xD800, 0xDFFF),
    (0xE000, 0xF8FF),
    (0xFDD0, 0xFDEF),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0xFFFE, 0xFFFF),
    (0xE0000, 0xE007F),
    (0xF0000, 0x10FFFF),
)


def _forbidden(code: int) -> bool:
    return any(low <= code <= high for low, high in FORBIDDEN_RANGES)


def _check_text(text: str) -> str:
    flat = re.sub(r"[ \t\r\n]+", " ", text)
    for char in flat:
        if _forbidden(ord(char)):
            raise _reject("the diagram text contained a control or invisible character")
    return flat


def _escape_text(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attribute(text: str) -> str:
    return _escape_text(text).replace('"', "&quot;")


def _local(tag: object) -> str:
    if not isinstance(tag, str) or not tag.startswith("{" + SVG_NS + "}"):
        raise _reject("the diagram contained an element outside the SVG namespace")
    return tag[len(SVG_NS) + 2 :]


def _parse(text: str) -> Element:
    if not isinstance(text, str):
        raise _reject("the diagram was not text")
    if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise _reject("the diagram is larger than the assistant may return")
    body = _PROLOGUE.sub("", text, count=1).strip(_WS)
    if not body.startswith("<svg"):
        raise _reject("the answer was not an SVG document")
    if _FORBIDDEN_MARKUP.search(body):
        raise _reject("the diagram contained a declaration, comment, instruction or namespace prefix")
    try:
        return SafeET.fromstring(body.encode("utf-8"), forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException:
        raise _reject("the diagram contained a declaration that is not allowed") from None
    except SafeET.ParseError as exc:
        rejected = _reject("the diagram is not well-formed SVG")
        rejected.parser_detail = str(exc)
        raise rejected from None
    except (ValueError, UnicodeError, RecursionError):
        raise _reject("the diagram is not well-formed SVG") from None


def _structure(root: Element) -> list[tuple[Element, str, int]]:
    flat: list[tuple[Element, str, int]] = []
    stack: list[tuple[Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise _reject("the diagram is nested too deeply")
        flat.append((element, _local(element.tag), depth))
        if len(flat) > MAX_ELEMENTS:
            raise _reject("the diagram has too many elements")
        stack.extend((child, depth + 1) for child in reversed(list(element)))
    return flat


def _collect_ids(flat: list[tuple[Element, str, int]]) -> dict[str, str]:
    ids: dict[str, str] = {}
    for element, name, _depth in flat:
        value = element.attrib.get("id")
        if value is None:
            continue
        if not _ID.fullmatch(value):
            raise _reject("the diagram has an invalid id")
        if value in ids:
            raise _reject("the diagram repeats an id")
        ids[value] = name
    return ids


def _attributes(element: Element, name: str, ids: dict[str, str], prefix: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key, value in element.attrib.items():
        value = re.sub(r"[ \t\r\n]+", " ", value.strip(_WS))
        if key == "id":
            out.append((key, f"{prefix}-{value}"))
            continue
        if key in REFERENCES:
            match = _URL_REF.fullmatch(value)
            if match is None or ids.get(match.group(1)) != "marker":
                raise _reject("the diagram referred to something other than one of its own markers")
            out.append((key, f"url(#{prefix}-{match.group(1)})"))
            continue
        check = ATTRIBUTES.get(key)
        if check is None:
            raise _reject(f"the diagram used an attribute that is not allowed on {name}")
        if name == "svg" and key in ("width", "height"):
            valid = _is_root_size(value)
        elif key == "viewBox" and name not in ("svg", "marker"):
            valid = False
        else:
            valid = check(value)
        if not valid:
            raise _reject(f"the diagram had an invalid {key} value")
        out.append((key, value))
    return out


def _children_text(element: Element, name: str) -> str:
    if name in PLAIN_TEXT_ELEMENTS:
        if len(element):
            raise _reject(f"the diagram's {name} held more than text")
        text = _check_text(element.text or "")
        if len(text) > MAX_TEXT_CHARS:
            raise _reject(f"the diagram's {name} is too long")
        return _escape_text(text)
    return ""


def _emit(element: Element, ids: dict[str, str], prefix: str, root: bool) -> str:
    name = _local(element.tag)
    if name not in ELEMENTS or (name == "svg" and not root):
        raise _reject("the diagram used an element that is not allowed")
    attributes = _attributes(element, name, ids, prefix)
    if root:
        keys = {key for key, _ in attributes}
        view_box = dict(attributes).get("viewBox")
        if view_box is None:
            raise _reject("the diagram has no viewBox")
        box = _numbers(view_box) or [0, 0, 0, 0]
        if "width" not in keys:
            attributes.append(("width", _format(box[2])))
        if "height" not in keys:
            attributes.append(("height", _format(box[3])))
        attributes.insert(0, ("xmlns", SVG_NS))
    rendered = "".join(f' {key}="{_escape_attribute(value)}"' for key, value in attributes)
    inner = _children_text(element, name)
    if name in PLAIN_TEXT_ELEMENTS:
        return f"<{name}{rendered}>{inner}</{name}>"
    if name in TEXT_ELEMENTS:
        parts = [_escape_text(_check_text(element.text or ""))]
        for child in element:
            parts.append(_emit(child, ids, prefix, False))
            parts.append(_escape_text(_check_text(child.tail or "")))
        return f"<{name}{rendered}>{''.join(parts)}</{name}>"
    if (element.text or "").strip(_WS):
        raise _reject("the diagram had loose text outside a text element")
    parts = []
    for child in element:
        if (child.tail or "").strip(_WS):
            raise _reject("the diagram had loose text outside a text element")
        parts.append(_emit(child, ids, prefix, False))
    return f"<{name}{rendered}>{''.join(parts)}</{name}>"


def _format(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.4f}".rstrip("0").rstrip(".")


def new_prefix() -> str:
    return "d" + secrets.token_hex(4)


def sanitize_svg(text: str, *, prefix: str | None = None) -> str:
    root = _parse(text)
    flat = _structure(root)
    if _local(root.tag) != "svg":
        raise _reject("the answer was not an SVG document")
    ids = _collect_ids(flat)
    chosen = prefix or new_prefix()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,15}", chosen):
        raise _reject("the id prefix is invalid")
    out = _emit(root, ids, chosen, True)
    if len(out.encode("utf-8")) > MAX_BYTES:
        raise _reject("the diagram is larger than the assistant may return")
    return out


def clean_caption(text: object) -> str:
    if not isinstance(text, str):
        raise _reject("the diagram has no caption")
    flat = _check_text(text).strip(_WS)
    if not flat:
        raise _reject("the diagram has no caption")
    if len(flat) > MAX_CAPTION_CHARS:
        raise _reject("the diagram's caption is too long")
    return flat


def build_figure(caption: object, svg: str, *, prefix: str | None = None) -> str:
    try:
        cleaned = clean_caption(caption)
        body = sanitize_svg(svg, prefix=prefix)
    except DiagramRejected as exc:
        log.warning(
            "diagram rejected: reason=%s parser=%s svg_bytes=%d",
            exc,
            exc.parser_detail,
            len(svg.encode("utf-8", "replace")) if isinstance(svg, str) else -1,
        )
        raise
    return (
        '<figure class="agnes-diagram" data-agnes-diagram="1">'
        f"<figcaption>{_escape_text(cleaned)}</figcaption>{body}</figure>"
    )
