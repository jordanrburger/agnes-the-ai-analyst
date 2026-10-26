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
MAX_BYTES = 200_000
MAX_ELEMENTS = 5000
MAX_DEPTH = 12
MAX_REFERENCE_DEPTH = 100
MAX_REFERENCE_CHAIN = 8
MAX_MARKER_VERTICES = 400
MIN_DASH = 0.5
MAX_REGION_PERCENT = 300
MAX_REGION_FRACTION = 3
MAX_REGION_SPAN = 2
MAX_PATH_BYTES = 8192
MAX_ROOT_SIZE = 4000
MAX_COORDINATE = 100000
MAX_CAPTION_CHARS = 200
MAX_TEXT_CHARS = 500
MAX_LIST_CHARS = 2000
MAX_DASHES = 32
MAX_FILTERS = 32
MAX_FILTER_PRIMITIVES = 16
MAX_FILTERED = 200
MAX_BLUR = 50
MAX_MORPHOLOGY = 50
MAX_OCTAVES = 6
MAX_DISPLACEMENT = 500
MAX_PERCENT = 1000
_WS = " \t\r\n"

SHAPES = frozenset({"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"})
GRAPHICS = SHAPES | {"g", "text", "use"}
GRADIENTS = frozenset({"linearGradient", "radialGradient"})
PAINT_SERVERS = GRADIENTS | {"pattern"}
PRIMITIVES = frozenset(
    {
        "feGaussianBlur",
        "feTurbulence",
        "feDisplacementMap",
        "feColorMatrix",
        "feOffset",
        "feBlend",
        "feComposite",
        "feMerge",
        "feFlood",
        "feMorphology",
        "feDropShadow",
    }
)
USE_TARGETS = GRAPHICS | {"symbol"}
TEXT_ELEMENTS = frozenset({"text", "tspan"})
PLAIN_TEXT_ELEMENTS = frozenset({"title", "desc"})
_CONTAINER_CHILDREN = (
    GRAPHICS | PAINT_SERVERS | {"title", "desc", "defs", "pattern", "clipPath", "mask", "symbol", "marker", "filter"}
)
CHILDREN: dict[str, frozenset[str]] = {
    "svg": _CONTAINER_CHILDREN,
    "g": _CONTAINER_CHILDREN,
    "defs": _CONTAINER_CHILDREN,
    "marker": _CONTAINER_CHILDREN,
    "pattern": _CONTAINER_CHILDREN,
    "mask": _CONTAINER_CHILDREN,
    "clipPath": _CONTAINER_CHILDREN,
    "symbol": _CONTAINER_CHILDREN,
    "use": frozenset({"title", "desc"}),
    "text": frozenset({"tspan"}),
    "tspan": frozenset({"tspan"}),
    "linearGradient": frozenset({"stop"}),
    "radialGradient": frozenset({"stop"}),
    "filter": PRIMITIVES,
    "feMerge": frozenset({"feMergeNode"}),
}
for _shape in SHAPES:
    CHILDREN[_shape] = frozenset({"title", "desc"})
ELEMENTS = frozenset(set(CHILDREN) | PLAIN_TEXT_ELEMENTS | {"stop", "feMergeNode"} | PRIMITIVES)

_NUM = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"
_NUMBER = re.compile(_NUM, re.ASCII)
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,29}", re.ASCII)
_URL_REF = re.compile(r"url\(#([A-Za-z][A-Za-z0-9_-]{0,29})\)", re.ASCII)
_HASH_REF = re.compile(r"#([A-Za-z][A-Za-z0-9_-]{0,29})", re.ASCII)
_RESULT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,29}", re.ASCII)
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", re.ASCII)
_COLOR_FN = re.compile(r"(?:rgba?|hsla?)\(([0-9a-zA-Z.%,+\- /]{1,100})\)", re.ASCII)
_COLOR_COMPONENT = re.compile(rf"({_NUM})(?:%|deg|grad|rad|turn)?", re.ASCII)
_FONT_FAMILY = re.compile(r"[A-Za-z0-9 ,'\"\-]{1,100}", re.ASCII)
_FONT_SIZE = re.compile(rf"({_NUM})(?:px)?", re.ASCII)
_ASPECT = re.compile(
    r"(?:none|x(?:Min|Mid|Max)Y(?:Min|Mid|Max))(?: (?:meet|slice))?",
    re.ASCII,
)
_FONT_WEIGHT = re.compile(r"normal|bold|bolder|lighter|[1-9]00", re.ASCII)
_LIST_ITEM = re.compile(rf"\s*({_NUM})(?:\s*,\s*|\s+|\s*$)", re.ASCII)
_PATH_TOKEN = re.compile(rf"\s*(?:([MmLlHhVvCcSsQqTtAaZz])|({_NUM}))\s*,?", re.ASCII)
_PATH_NUMBER = re.compile(_NUM, re.ASCII)
_TRANSFORM = re.compile(r"\s*(translate|scale|rotate|matrix|skewX|skewY)\s*\(([^()]*)\)\s*,?", re.ASCII)
_PROLOGUE = re.compile(
    r'\A\s*<\?xml\s+version="1\.[0-9]"(?:\s+encoding="[A-Za-z0-9._-]+")?(?:\s+standalone="(?:yes|no)")?\s*\?>', re.ASCII
)
_FORBIDDEN_MARKUP = re.compile(r"<[!?]|xmlns:", re.IGNORECASE | re.ASCII)
_INTEGER = re.compile(r"[0-9]{1,3}", re.ASCII)
_PERCENT = re.compile(rf"({_NUM})%", re.ASCII)

_COLOR_NAMES = frozenset(
    [
        "aliceblue",
        "antiquewhite",
        "aqua",
        "aquamarine",
        "azure",
        "beige",
        "bisque",
        "black",
        "blanchedalmond",
        "blue",
        "blueviolet",
        "brown",
        "burlywood",
        "cadetblue",
        "chartreuse",
        "chocolate",
        "coral",
        "cornflowerblue",
        "cornsilk",
        "crimson",
        "cyan",
        "darkblue",
        "darkcyan",
        "darkgoldenrod",
        "darkgray",
        "darkgreen",
        "darkgrey",
        "darkkhaki",
        "darkmagenta",
        "darkolivegreen",
        "darkorange",
        "darkorchid",
        "darkred",
        "darksalmon",
        "darkseagreen",
        "darkslateblue",
        "darkslategray",
        "darkslategrey",
        "darkturquoise",
        "darkviolet",
        "deeppink",
        "deepskyblue",
        "dimgray",
        "dimgrey",
        "dodgerblue",
        "firebrick",
        "floralwhite",
        "forestgreen",
        "fuchsia",
        "gainsboro",
        "ghostwhite",
        "gold",
        "goldenrod",
        "gray",
        "green",
        "greenyellow",
        "grey",
        "honeydew",
        "hotpink",
        "indianred",
        "indigo",
        "ivory",
        "khaki",
        "lavender",
        "lavenderblush",
        "lawngreen",
        "lemonchiffon",
        "lightblue",
        "lightcoral",
        "lightcyan",
        "lightgoldenrodyellow",
        "lightgray",
        "lightgreen",
        "lightgrey",
        "lightpink",
        "lightsalmon",
        "lightseagreen",
        "lightskyblue",
        "lightslategray",
        "lightslategrey",
        "lightsteelblue",
        "lightyellow",
        "lime",
        "limegreen",
        "linen",
        "magenta",
        "maroon",
        "mediumaquamarine",
        "mediumblue",
        "mediumorchid",
        "mediumpurple",
        "mediumseagreen",
        "mediumslateblue",
        "mediumspringgreen",
        "mediumturquoise",
        "mediumvioletred",
        "midnightblue",
        "mintcream",
        "mistyrose",
        "moccasin",
        "navajowhite",
        "navy",
        "oldlace",
        "olive",
        "olivedrab",
        "orange",
        "orangered",
        "orchid",
        "palegoldenrod",
        "palegreen",
        "paleturquoise",
        "palevioletred",
        "papayawhip",
        "peachpuff",
        "peru",
        "pink",
        "plum",
        "powderblue",
        "purple",
        "rebeccapurple",
        "red",
        "rosybrown",
        "royalblue",
        "saddlebrown",
        "salmon",
        "sandybrown",
        "seagreen",
        "seashell",
        "sienna",
        "silver",
        "skyblue",
        "slateblue",
        "slategray",
        "slategrey",
        "snow",
        "springgreen",
        "steelblue",
        "tan",
        "teal",
        "thistle",
        "tomato",
        "turquoise",
        "violet",
        "wheat",
        "white",
        "whitesmoke",
        "yellow",
        "yellowgreen",
        "transparent",
        "none",
        "currentcolor",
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
_BLEND_MODES = [
    "normal",
    "multiply",
    "screen",
    "darken",
    "lighten",
    "overlay",
    "color-dodge",
    "color-burn",
    "hard-light",
    "soft-light",
    "difference",
    "exclusion",
    "hue",
    "saturation",
    "color",
    "luminosity",
]

TRANSFORM_ARGS = {
    "translate": (1, 2),
    "scale": (1, 2),
    "rotate": (1, 3),
    "matrix": (6, 6),
    "skewX": (1, 1),
    "skewY": (1, 1),
}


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
    if not text or len(text) > MAX_LIST_CHARS:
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


def _percent(value: str) -> float | None:
    match = _PERCENT.fullmatch(value.strip(_WS))
    if match is None:
        return None
    number = float(match.group(1))
    if not math.isfinite(number) or abs(number) > MAX_PERCENT:
        return None
    return number


def _is_number(value: str) -> bool:
    return _number(value.strip(_WS)) is not None


def _is_size(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and number >= 0


def _is_length(value: str) -> bool:
    return _is_number(value) or _percent(value) is not None


def _is_positive_length(value: str) -> bool:
    number = _number(value.strip(_WS))
    if number is not None:
        return number > 0
    percent = _percent(value)
    return percent is not None and percent > 0


def _is_unit(value: str) -> bool:
    number = _number(value.strip(_WS))
    if number is not None:
        return 0 <= number <= 1
    percent = _percent(value)
    return percent is not None and 0 <= percent <= 100


def _is_color(value: str) -> bool:
    text = value.strip(_WS)
    if _HEX.fullmatch(text) or text.lower() in _COLOR_NAMES:
        return True
    match = _COLOR_FN.fullmatch(text)
    if match is None:
        return False
    parts = [part for part in re.split(r"[ ,/]+", match.group(1).strip()) if part]
    if not 3 <= len(parts) <= 4:
        return False
    for part in parts:
        component = _COLOR_COMPONENT.fullmatch(part)
        if component is None or _number(component.group(1)) is None:
            return False
    return True


def _is_points(value: str) -> bool:
    found = _numbers(value)
    return found is not None and len(found) >= 2 and len(found) % 2 == 0


def _is_dasharray(value: str) -> bool:
    found = _numbers(value)
    return found is not None and 1 <= len(found) <= MAX_DASHES and all(item >= MIN_DASH for item in found)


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
    return number is not None and number >= 0


def _is_decoration(value: str) -> bool:
    return all(part in ("none", "underline", "overline", "line-through") for part in value.strip(_WS).split(" "))


def _is_miter_limit(value: str) -> bool:
    number = _number(value.strip(_WS))
    return number is not None and number >= 1


def _one_of(*allowed: str) -> Callable[[str], bool]:
    options = frozenset(allowed)
    return lambda value: value.strip(_WS) in options


def _bounded_list(low: int, high: int, maximum: float) -> Callable[[str], bool]:
    def check(value: str) -> bool:
        found = _numbers(value)
        return found is not None and low <= len(found) <= high and all(0 <= item <= maximum for item in found)

    return check


def _bounded_number(maximum: float) -> Callable[[str], bool]:
    def check(value: str) -> bool:
        number = _number(value.strip(_WS))
        return number is not None and abs(number) <= maximum

    return check


def _is_octaves(value: str) -> bool:
    text = value.strip(_WS)
    return bool(_INTEGER.fullmatch(text)) and int(text) <= MAX_OCTAVES


def _is_input(value: str) -> bool:
    text = value.strip(_WS)
    return text in ("SourceGraphic", "SourceAlpha") or bool(_RESULT_NAME.fullmatch(text))


def _is_result(value: str) -> bool:
    return bool(_RESULT_NAME.fullmatch(value.strip(_WS)))


def _is_matrix_values(value: str) -> bool:
    found = _numbers(value)
    return found is not None and 1 <= len(found) <= 20


def _is_none(value: str) -> bool:
    return value.strip(_WS) == "none"


class _Ref:
    def __init__(self, types: frozenset[str], plain: Callable[[str], bool] | None = None, hashed: bool = False) -> None:
        self.types = types
        self.plain = plain
        self.hashed = hashed


_UNITS = _one_of("userSpaceOnUse", "objectBoundingBox")
_PAINT = _Ref(PAINT_SERVERS, _is_color)

_INHERITED: dict[str, object] = {
    "fill": _PAINT,
    "stroke": _PAINT,
    "stroke-width": _is_size,
    "stroke-opacity": _is_unit,
    "fill-opacity": _is_unit,
    "stroke-dasharray": _is_dasharray,
    "stroke-dashoffset": _is_number,
    "stroke-linecap": _one_of("butt", "round", "square"),
    "stroke-linejoin": _one_of("miter", "round", "bevel"),
    "stroke-miterlimit": _is_miter_limit,
    "fill-rule": _one_of("nonzero", "evenodd"),
    "clip-rule": _one_of("nonzero", "evenodd"),
    "color": _is_color,
}
_MARKERS: dict[str, object] = {
    "marker-start": _Ref(frozenset({"marker"}), _is_none),
    "marker-mid": _Ref(frozenset({"marker"}), _is_none),
    "marker-end": _Ref(frozenset({"marker"}), _is_none),
}
_TEXT: dict[str, object] = {
    "font-family": lambda value: bool(_FONT_FAMILY.fullmatch(value.strip(_WS))),
    "font-size": _is_font_size,
    "font-weight": lambda value: bool(_FONT_WEIGHT.fullmatch(value.strip(_WS))),
    "font-style": _one_of("normal", "italic", "oblique"),
    "text-anchor": _one_of("start", "middle", "end"),
    "dominant-baseline": lambda value: value.strip(_WS) in _BASELINES,
    "letter-spacing": _is_number,
    "text-decoration": _is_decoration,
}
_EFFECTS: dict[str, object] = {
    "opacity": _is_unit,
    "filter": _Ref(frozenset({"filter"}), _is_none),
    "clip-path": _Ref(frozenset({"clipPath"}), _is_none),
    "mask": _Ref(frozenset({"mask"}), _is_none),
}
_ALL: dict[str, object] = {**_INHERITED, **_TEXT, **_EFFECTS, "transform": _is_transform}
PRESENTATION = frozenset(_ALL)
_ROOT: dict[str, object] = {key: check for key, check in _ALL.items() if key != "transform"}
_REGION: dict[str, object] = {
    "x": _is_length,
    "y": _is_length,
    "width": _is_positive_length,
    "height": _is_positive_length,
}
_PRIMITIVE: dict[str, object] = {**_REGION, "result": _is_result}
_ASPECT_ATTRIBUTE: dict[str, object] = {"preserveAspectRatio": lambda value: bool(_ASPECT.fullmatch(value.strip(_WS)))}
_POSITION: dict[str, object] = {"x": _is_number, "y": _is_number, "dx": _is_number, "dy": _is_number}

ELEMENT_ATTRIBUTES: dict[str, dict[str, object]] = {
    "svg": {**_ROOT, "viewBox": _is_view_box, "width": _is_root_size, "height": _is_root_size, **_ASPECT_ATTRIBUTE},
    "g": dict(_ALL),
    "defs": {},
    "title": {},
    "desc": {},
    "path": {**_ALL, **_MARKERS, "d": _is_path},
    "rect": {
        **_ALL,
        "x": _is_number,
        "y": _is_number,
        "width": _is_size,
        "height": _is_size,
        "rx": _is_size,
        "ry": _is_size,
    },
    "circle": {**_ALL, "cx": _is_number, "cy": _is_number, "r": _is_size},
    "ellipse": {**_ALL, "cx": _is_number, "cy": _is_number, "rx": _is_size, "ry": _is_size},
    "line": {**_ALL, **_MARKERS, "x1": _is_number, "y1": _is_number, "x2": _is_number, "y2": _is_number},
    "polyline": {**_ALL, **_MARKERS, "points": _is_points},
    "polygon": {**_ALL, **_MARKERS, "points": _is_points},
    "text": {**_ALL, **_POSITION},
    "tspan": {**_ALL, **_POSITION},
    "use": {
        **_ALL,
        "href": _Ref(USE_TARGETS, None, True),
        "x": _is_number,
        "y": _is_number,
        "width": _is_size,
        "height": _is_size,
    },
    "symbol": {**_INHERITED, **_TEXT, "viewBox": _is_view_box, **_ASPECT_ATTRIBUTE},
    "marker": {
        **_INHERITED,
        **_TEXT,
        "viewBox": _is_view_box,
        "refX": _is_number,
        "refY": _is_number,
        "markerWidth": _is_size,
        "markerHeight": _is_size,
        "orient": _is_orient,
        "markerUnits": _one_of("strokeWidth", "userSpaceOnUse"),
        **_ASPECT_ATTRIBUTE,
    },
    "linearGradient": {
        "x1": _is_length,
        "y1": _is_length,
        "x2": _is_length,
        "y2": _is_length,
        "gradientUnits": _UNITS,
        "gradientTransform": _is_transform,
        "spreadMethod": _one_of("pad", "reflect", "repeat"),
    },
    "radialGradient": {
        "cx": _is_length,
        "cy": _is_length,
        "r": _is_length,
        "fx": _is_length,
        "fy": _is_length,
        "gradientUnits": _UNITS,
        "gradientTransform": _is_transform,
        "spreadMethod": _one_of("pad", "reflect", "repeat"),
    },
    "stop": {"offset": _is_unit, "stop-color": _is_color, "stop-opacity": _is_unit},
    "pattern": {
        **_INHERITED,
        **_TEXT,
        **_REGION,
        "patternUnits": _UNITS,
        "patternContentUnits": _UNITS,
        "patternTransform": _is_transform,
        "viewBox": _is_view_box,
        **_ASPECT_ATTRIBUTE,
    },
    "clipPath": {**_INHERITED, **_TEXT, "clipPathUnits": _UNITS, "transform": _is_transform},
    "mask": {**_INHERITED, **_TEXT, **_REGION, "maskUnits": _UNITS, "maskContentUnits": _UNITS},
    "filter": {**_REGION, "filterUnits": _UNITS, "primitiveUnits": _one_of("userSpaceOnUse")},
    "feGaussianBlur": {**_PRIMITIVE, "in": _is_input, "stdDeviation": _bounded_list(1, 2, MAX_BLUR)},
    "feOffset": {**_PRIMITIVE, "in": _is_input, "dx": _is_number, "dy": _is_number},
    "feFlood": {**_PRIMITIVE, "flood-color": _is_color, "flood-opacity": _is_unit},
    "feColorMatrix": {
        **_PRIMITIVE,
        "in": _is_input,
        "type": _one_of("matrix", "saturate", "hueRotate", "luminanceToAlpha"),
        "values": _is_matrix_values,
    },
    "feBlend": {**_PRIMITIVE, "in": _is_input, "in2": _is_input, "mode": _one_of(*_BLEND_MODES)},
    "feComposite": {
        **_PRIMITIVE,
        "in": _is_input,
        "in2": _is_input,
        "operator": _one_of("over", "in", "out", "atop", "xor", "arithmetic", "lighter"),
        "k1": _is_number,
        "k2": _is_number,
        "k3": _is_number,
        "k4": _is_number,
    },
    "feMerge": dict(_PRIMITIVE),
    "feMergeNode": {"in": _is_input},
    "feMorphology": {
        **_PRIMITIVE,
        "in": _is_input,
        "operator": _one_of("erode", "dilate"),
        "radius": _bounded_list(1, 2, MAX_MORPHOLOGY),
    },
    "feTurbulence": {
        **_PRIMITIVE,
        "baseFrequency": _bounded_list(1, 2, 100),
        "numOctaves": _is_octaves,
        "seed": _is_number,
        "stitchTiles": _one_of("stitch", "noStitch"),
        "type": _one_of("fractalNoise", "turbulence"),
    },
    "feDisplacementMap": {
        **_PRIMITIVE,
        "in": _is_input,
        "in2": _is_input,
        "scale": _bounded_number(MAX_DISPLACEMENT),
        "xChannelSelector": _one_of("R", "G", "B", "A"),
        "yChannelSelector": _one_of("R", "G", "B", "A"),
    },
    "feDropShadow": {
        **_PRIMITIVE,
        "in": _is_input,
        "stdDeviation": _bounded_list(1, 2, MAX_BLUR),
        "dx": _is_number,
        "dy": _is_number,
        "flood-color": _is_color,
        "flood-opacity": _is_unit,
    },
}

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


class _Context:
    def __init__(self, prefix: str, ids: dict[str, str], elements: dict[str, Element]) -> None:
        self.prefix = prefix
        self.ids = ids
        self.elements = elements
        self.edges: dict[int, list[tuple[str, str]]] = {}
        self.extent = 0.0
        self.in_marker = 0


def _collect_ids(flat: list[tuple[Element, str, int]]) -> tuple[dict[str, str], dict[str, Element]]:
    ids: dict[str, str] = {}
    elements: dict[str, Element] = {}
    for element, name, _depth in flat:
        value = element.attrib.get("id")
        if value is None:
            continue
        if not _ID.fullmatch(value):
            raise _reject("the diagram has an invalid id")
        if value in ids:
            raise _reject("the diagram repeats an id")
        ids[value] = name
        elements[value] = element
    return ids, elements


def _resolve(check: _Ref, key: str, value: str, element: Element, ctx: _Context) -> str:
    match = (_HASH_REF if check.hashed else _URL_REF).fullmatch(value)
    if match is None:
        if check.plain is not None and check.plain(value):
            return value
        raise _reject(f"the diagram had an invalid {key} value")
    target = match.group(1)
    if ctx.ids.get(target) not in check.types:
        raise _reject("the diagram referred to something that is not in the drawing or is of the wrong kind")
    if key.startswith("marker-") and ctx.in_marker:
        raise _reject("a marker in the diagram uses another marker")
    kind = "use" if key == "href" else "filter" if key == "filter" else "marker" if key.startswith("marker-") else "ref"
    ctx.edges.setdefault(id(element), []).append((target, kind))
    rewritten = f"{ctx.prefix}-{target}"
    return f"#{rewritten}" if check.hashed else f"url(#{rewritten})"


def _attributes(element: Element, name: str, ctx: _Context) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    allowed = ELEMENT_ATTRIBUTES[name]
    for key, value in element.attrib.items():
        value = re.sub(r"[ \t\r\n]+", " ", value.strip(_WS))
        if key == "id":
            out.append((key, f"{ctx.prefix}-{value}"))
            continue
        check = allowed.get(key)
        if check is None:
            raise _reject(f"the diagram used an attribute that is not allowed on {name}")
        if isinstance(check, _Ref):
            out.append((key, _resolve(check, key, value, element, ctx)))
            continue
        if not check(value):  # type: ignore[operator]
            raise _reject(f"the diagram had an invalid {key} value")
        out.append((key, value))
    return out


def _check_region(node: Element, units: str, ctx: _Context) -> None:
    for key in ("x", "y", "width", "height"):
        value = node.attrib.get(key)
        if value is None:
            continue
        text = value.strip(_WS)
        percent = _percent(text)
        limit: float
        if percent is not None:
            limit = MAX_REGION_PERCENT
            found = abs(percent)
        else:
            number = _number(text)
            if number is None:
                continue
            found = abs(number)
            limit = MAX_REGION_FRACTION if units == "objectBoundingBox" else MAX_REGION_SPAN * ctx.extent
        if found > limit:
            raise _reject("a filter in the diagram covers an area that is too large")


def _check_filter(element: Element, ctx: _Context) -> None:
    children = list(element)
    if len(children) > MAX_FILTER_PRIMITIVES:
        raise _reject("a filter in the diagram has too many steps")
    _check_region(element, element.attrib.get("filterUnits", "objectBoundingBox").strip(_WS), ctx)
    primitive_units = element.attrib.get("primitiveUnits", "userSpaceOnUse").strip(_WS)
    for child in children:
        _check_region(child, primitive_units, ctx)
    results: set[str] = set()

    def known(node: Element, key: str) -> None:
        value = node.attrib.get(key)
        if value is None:
            return
        text = value.strip(_WS)
        if text not in ("SourceGraphic", "SourceAlpha") and text not in results:
            raise _reject("a filter in the diagram used an input that does not exist")

    for child in children:
        name = _local(child.tag)
        known(child, "in")
        known(child, "in2")
        if name == "feMerge":
            for node in child:
                known(node, "in")
        if name == "feColorMatrix":
            kind = child.attrib.get("type", "matrix").strip(_WS)
            values = child.attrib.get("values")
            if values is not None:
                found = _numbers(values)
                expected = {"matrix": 20, "saturate": 1, "hueRotate": 1}.get(kind)
                if found is None or expected is None or len(found) != expected:
                    raise _reject("a filter in the diagram has the wrong number of colour matrix values")
        result = child.attrib.get("result")
        if result is not None:
            results.add(result.strip(_WS))


def _children_text(element: Element, name: str) -> str:
    if name in PLAIN_TEXT_ELEMENTS:
        if len(element):
            raise _reject(f"the diagram's {name} held more than text")
        text = _check_text(element.text or "")
        if len(text) > MAX_TEXT_CHARS:
            raise _reject(f"the diagram's {name} is too long")
        return _escape_text(text)
    return ""


def _emit(element: Element, ctx: _Context, root: bool, parent: str | None) -> str:
    name = _local(element.tag)
    if name not in ELEMENTS or (name == "svg" and not root):
        raise _reject("the diagram used an element that is not allowed")
    if parent is not None and name not in CHILDREN.get(parent, frozenset()):
        raise _reject("the diagram placed an element where it is not allowed")
    if name == "filter":
        _check_filter(element, ctx)
    if name == "use" and ctx.in_marker:
        raise _reject("a marker in the diagram reuses other shapes")
    if name == "marker":
        ctx.in_marker += 1
    try:
        return _emit_body(element, name, ctx, root)
    finally:
        if name == "marker":
            ctx.in_marker -= 1


def _emit_body(element: Element, name: str, ctx: _Context, root: bool) -> str:
    attributes = _attributes(element, name, ctx)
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
            parts.append(_emit(child, ctx, False, name))
            parts.append(_escape_text(_check_text(child.tail or "")))
        return f"<{name}{rendered}>{''.join(parts)}</{name}>"
    if (element.text or "").strip(_WS):
        raise _reject("the diagram had loose text outside a text element")
    parts = []
    for child in element:
        if (child.tail or "").strip(_WS):
            raise _reject("the diagram had loose text outside a text element")
        parts.append(_emit(child, ctx, False, name))
    return f"<{name}{rendered}>{''.join(parts)}</{name}>"


def _vertices(element: Element) -> int:
    name = _local(element.tag)
    if name == "line":
        return 2
    if name in ("polyline", "polygon"):
        return len(_numbers(element.attrib.get("points", "")) or []) // 2
    if name == "path":
        text = element.attrib.get("d", "")
        return len(_PATH_NUMBER.findall(text)) + len(re.findall(r"[Zz]", text))
    return 1


def _check_references(root: Element, ctx: _Context) -> None:
    memo: dict[int, tuple[int, int, int]] = {}
    active: set[int] = set()

    def visit(element: Element, depth: int) -> tuple[int, int, int]:
        key = id(element)
        if key in memo:
            return memo[key]
        if depth > MAX_REFERENCE_DEPTH:
            raise _reject("the diagram's references are nested too deeply")
        if key in active:
            raise _reject("the diagram refers to itself")
        active.add(key)
        nodes, filtered, chain = 1, 0, 0
        for child in element:
            child_nodes, child_filtered, child_chain = visit(child, depth + 1)
            nodes += child_nodes
            filtered += child_filtered
            chain = max(chain, child_chain)
        for target, kind in ctx.edges.get(key, ()):
            target_nodes, target_filtered, target_chain = visit(ctx.elements[target], depth + 1)
            if ctx.ids.get(target) in GRADIENTS:
                continue
            if kind == "marker":
                vertices = _vertices(element)
                if vertices > MAX_MARKER_VERTICES:
                    raise _reject("a shape with markers has too many points")
                target_nodes *= max(1, vertices)
                target_filtered *= max(1, vertices)
            nodes += target_nodes
            filtered += target_filtered + (1 if kind == "filter" else 0)
            chain = max(chain, target_chain + 1)
        if chain > MAX_REFERENCE_CHAIN:
            raise _reject("the diagram's references are chained too deeply")
        active.discard(key)
        result = (min(nodes, MAX_ELEMENTS + 1), min(filtered, MAX_FILTERED + 1), chain)
        memo[key] = result
        return result

    nodes, filtered, _chain = visit(root, 1)
    if nodes > MAX_ELEMENTS:
        raise _reject("the diagram expands to too many elements")
    if filtered > MAX_FILTERED:
        raise _reject("the diagram applies filters too many times")


def _format(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:.4f}".rstrip("0").rstrip(".")


def new_prefix() -> str:
    return "d" + secrets.token_hex(4)


def sanitize_svg(text: str, *, prefix: str | None = None) -> str:
    root = _parse(text)
    flat = _structure(root)
    if _local(root.tag) != "svg":
        raise _reject("the answer was not an SVG document")
    if sum(1 for _, name, _ in flat if name == "filter") > MAX_FILTERS:
        raise _reject("the diagram has too many filters")
    ids, elements = _collect_ids(flat)
    chosen = prefix or new_prefix()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,8}", chosen):
        raise _reject("the id prefix is invalid")
    ctx = _Context(chosen, ids, elements)
    box = _numbers(root.attrib.get("viewBox", ""))
    ctx.extent = max(box[2], box[3]) if box is not None and len(box) == 4 else 0.0
    out = _emit(root, ctx, True, None)
    _check_references(root, ctx)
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
