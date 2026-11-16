"""The deterministic half of the viewer-data security review.

In ``viewer`` data mode the reader's own rows are handed to the author's
JavaScript. The document is sandboxed (opaque origin, ``connect-src`` = the
reader host only, ``form-action 'none'``, no ``'unsafe-eval'``), so what is
left to carry the rows away is NAVIGATION and its relatives: assigning
``location``, ``window.open``, an anchor whose ``href`` is built from the
rows and then clicked, a script-inserted ``<meta http-equiv=refresh>``,
``postMessage`` to an opener, WebRTC ICE server URLs (not governed by
``connect-src``) and similar.

:func:`scan_html` reads a version's HTML the way a browser would run it —
inline scripts, event-handler attributes, ``javascript:`` URLs, ``srcdoc``
(recursively) — and reports:

- **sinks** — places a value can leave the page. A sink whose argument is a
  fixed string (or a ``const`` bound to one, or a local ``blob:``/``data:``
  URL) is ignored: a link to the docs is not a leak. A sink with a computed
  argument is ``high`` when the same code segment reads the live-data helper,
  ``medium`` when another segment does (global scope is shared, but the flow
  is not provable here), ``low`` otherwise;
- **obfuscation** — string-built property access (``window['loc'+'ation']``,
  ``self[atob('...')]``), encoders, escape-heavy strings, very long encoded
  literals, dynamic code. String-built access is ``high`` on its own: it has
  no honest use and it is exactly how a sink or the helper itself would be
  hidden from the patterns above;
- a few **static** facts (a fixed meta refresh, an external script tag) as
  ``low`` context.

Any ``high`` finding is a HARD hit: the version is flagged without asking a
model. Everything else is context for the LLM half
(:mod:`src.artifacts.code_review`), which answers the actual question — can
data from the live-data API leave the page. This pass is a tripwire, not a
proof: a determined author can write a flow no regex follows, which is why
the model sees the code too and why nothing here ever APPROVES code that has
a script.

"No author script at all" — the one verdict decided without a model — is NOT
"this parser found no script": Python's ``HTMLParser`` is not a browser, and
every place it reads markup differently (``<script/>``, which a browser opens
rather than closes; a double-escaped ``<!--<script>`` that a browser runs
past the first ``</script>``; a type a browser runs that we did not list) was
an approval of code nobody reviewed (review round 4). That verdict rests on
:func:`active_content_markers` instead: a parser-independent, deliberately
over-eager text rule. A document with any marker goes to the model (or to an
admin), whatever the parser made of it.

Pure: no database, no network, no clock. Bounded: every regex is linear-time
(no nested quantifiers over the same class) and the input is capped by the
caller.
"""

from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

SEVERITIES: tuple[str, ...] = ("high", "medium", "low")

#: ``<script type=...>`` values a browser executes: the WHATWG "JavaScript
#: MIME type essence match" list (mimesniff §4.6, every one of them a classic
#: script per HTML §4.12.1), plus ``module`` and the empty type.
_JS_TYPES = frozenset(
    {
        "",
        "module",
        "application/ecmascript",
        "application/javascript",
        "application/x-ecmascript",
        "application/x-javascript",
        "text/ecmascript",
        "text/javascript",
        "text/javascript1.0",
        "text/javascript1.1",
        "text/javascript1.2",
        "text/javascript1.3",
        "text/javascript1.4",
        "text/javascript1.5",
        "text/jscript",
        "text/livescript",
        "text/x-ecmascript",
        "text/x-javascript",
    }
)

#: ``type`` values KNOWN to be data a browser never runs. Only these are
#: skipped; any other value — a type we did not anticipate — is read as code
#: and reviewed, because guessing "inert" wrongly is an unreviewed approval
#: while guessing "code" wrongly only costs a model call.
_INERT_TYPES = frozenset(
    {
        "importmap",
        "speculationrules",
        "text/plain",
        "text/html",
        "text/template",
        "text/x-template",
        "text/x-handlebars-template",
        "text/markdown",
        "text/csv",
    }
)


def _script_executes(values: dict[str, str | None]) -> bool:
    """Whether a browser (conservatively) runs an inline ``<script>`` with
    these attributes (HTML §4.12.1.1 "prepare the script element": an absent
    ``type`` falls back to ``language``, then to JavaScript)."""
    type_ = values.get("type")
    if type_ is None:
        language = (values.get("language") or "").strip()
        type_ = f"text/{language}" if language else ""
    kind = type_.strip().lower()
    if kind in _JS_TYPES:
        return True
    return not (kind in _INERT_TYPES or kind.endswith(("/json", "+json")))


#: Attributes whose value is a URL a browser may navigate to or run.
_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "xlink:href", "data", "ping", "background"})

_MAX_FINDINGS = 60

_URL_TRIM = "".join(chr(code) for code in range(0x21))


@dataclass(frozen=True)
class Segment:
    """One piece of author code as the browser would run it."""

    kind: str  # script | handler | js_url
    where: str
    code: str
    line: int


@dataclass(frozen=True)
class Finding:
    severity: str
    rule: str
    where: str
    why: str

    def as_dict(self) -> dict:
        return {"severity": self.severity, "rule": self.rule, "where": self.where, "why": self.why, "source": "scan"}


@dataclass
class ScanResult:
    segments: list[Segment] = field(default_factory=list)
    external_scripts: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    uses_data: bool = False
    #: ``<script`` start tags the parser saw (any type, inline or ``src``);
    #: compared with the raw text's count to detect a parser differential.
    script_tags: int = 0
    #: :func:`active_content_markers` of the whole document.
    active_markers: list[str] = field(default_factory=list)

    @property
    def hard_flag(self) -> bool:
        return any(f.severity == "high" for f in self.findings)

    @property
    def code_chars(self) -> int:
        return sum(len(s.code) for s in self.segments)


# ---------------------------------------------------------------------------
# HTML → segments
# ---------------------------------------------------------------------------


class _Collector(HTMLParser):
    def __init__(self, prefix: str) -> None:
        super().__init__(convert_charrefs=True)
        self.prefix = prefix
        self.segments: list[Segment] = []
        self.external: list[str] = []
        self.static: list[Finding] = []
        self.srcdocs: list[tuple[str, str]] = []
        self._script: tuple[bool, int] | None = None
        self._buf: list[str] = []
        self._n_script = 0
        self.script_tags = 0

    def _where(self, text: str) -> str:
        return f"{self.prefix}{text}"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        raw_values: dict[str, str | None] = {}
        for k, v in attrs:  # a browser keeps the FIRST of duplicate attributes
            raw_values.setdefault(k.lower(), v)
        values = {k: (v or "") for k, v in raw_values.items()}
        for name, value in attrs:
            key = name.lower()
            raw = value or ""
            if key.startswith("on") and raw.strip():
                self.segments.append(Segment("handler", self._where(f"{key} on <{tag}> (line {line})"), raw, line))
            elif key in _URL_ATTRS and raw.strip().lower().startswith("javascript:"):
                code = raw.strip()[len("javascript:") :]
                self.segments.append(
                    Segment("js_url", self._where(f"javascript: URL in {key} on <{tag}> (line {line})"), code, line)
                )
            elif key == "srcdoc" and raw.strip():
                self.srcdocs.append((raw, self._where(f"srcdoc on <{tag}> (line {line}) > ")))
            elif key == "ping" and raw.strip():
                self.static.append(
                    Finding(
                        "low",
                        "static_ping",
                        self._where(f"ping on <{tag}> (line {line})"),
                        "a fixed ping URL written in the HTML; it carries no data",
                    )
                )
        if tag == "script" and values.get("type", "").strip().lower() == "speculationrules":
            self.static.append(
                Finding(
                    "low",
                    "static_speculation_rules",
                    self._where(f"<script type=speculationrules> (line {line})"),
                    "fixed prefetch/prerender rules written in the HTML; they carry no data",
                )
            )
        if tag == "script":
            self.script_tags += 1
            src = values.get("src", "").strip()
            executable = _script_executes(raw_values)
            for key in ("src", "href", "xlink:href"):
                ref = values.get(key, "").strip(_URL_TRIM)
                if not ref:
                    continue
                self.external.append(ref)
                if not ref.startswith("/_static/"):
                    self.static.append(
                        Finding(
                            "low",
                            "external_script",
                            self._where(f"<script {key}> (line {line})"),
                            f"references {ref[:120]!r}; only Agnes's own /_static/ scripts can run under the "
                            "document's CSP, so this is not reviewed code",
                        )
                    )
            if src:
                self._script = None
            else:
                self._script = (executable, line)
                self._buf = []
        elif tag == "meta" and values.get("http-equiv", "").strip().lower() == "refresh":
            self.static.append(
                Finding(
                    "low",
                    "static_redirect",
                    self._where(f"<meta http-equiv=refresh> (line {line})"),
                    "a fixed refresh/redirect written in the HTML; it carries no data",
                )
            )
        elif tag == "link" and values.get("rel", "").strip().lower() in {
            "dns-prefetch",
            "preconnect",
            "prefetch",
            "prerender",
        }:
            self.static.append(
                Finding(
                    "low",
                    "static_prefetch",
                    self._where(f"<link rel={values.get('rel')}> (line {line})"),
                    "a fixed resource hint written in the HTML; it carries no data",
                )
            )

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # A browser ignores the self-closing slash on a non-void HTML element:
        # ``<script/>`` OPENS a script that runs up to ``</script>``. The base
        # class treats it as empty and would read that code as page text.
        self.handle_starttag(tag, attrs)
        if tag in self.CDATA_CONTENT_ELEMENTS:
            self.set_cdata_mode(tag)
        else:
            self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            executable, line = self._script
            code = "".join(self._buf)
            if executable and code.strip():
                self._n_script += 1
                self.segments.append(
                    Segment("script", self._where(f"inline script #{self._n_script} (line {line})"), code, line)
                )
            self._script = None
            self._buf = []


def _collect(html: str, prefix: str = "", depth: int = 0) -> tuple[list[Segment], list[str], list[Finding], int]:
    parser = _Collector(prefix)
    parser.feed(html)
    parser.close()
    if parser._script is not None:  # an unterminated <script> still runs to the end of the document
        parser.handle_endtag("script")
    segments, external, static = parser.segments, parser.external, parser.static
    if depth < 3:
        for body, where in parser.srcdocs:
            inner_segments, inner_external, inner_static, _inner_tags = _collect(body, where, depth + 1)
            segments += inner_segments
            external += inner_external
            static += inner_static
    return segments, external, static, parser.script_tags


# ---------------------------------------------------------------------------
# the parser-independent rule the no-model approval rests on
# ---------------------------------------------------------------------------

#: Anything in HTML that can run author code or act on its own. Matched on
#: the lower-cased text AND its entity-decoded form, so no parser decides.
#: Deliberately over-eager (``one = two`` in prose matches the handler rule):
#: a false positive costs one model call, a false negative is an approval of
#: unreviewed code. Every pattern is linear-time.
_TAG_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("script_tag", re.compile(r"<(?:[a-z0-9_-]+:)?script")),
    # an attribute starts after whitespace, ``/`` or a closing quote
    ("event_handler", re.compile(r"[\s/\"'`]on[a-z]+\s*=")),
    ("srcdoc", re.compile(r"srcdoc")),
    ("embedded_frame", re.compile(r"<(?:iframe|frame|object|embed|applet|portal|fencedframe)")),
    ("svg_animation", re.compile(r"<(?:[a-z0-9_-]+:)?(?:animate|set[\s/>]|handler|listener)")),
    ("meta_http_equiv", re.compile(r"http-equiv")),
    ("base_tag", re.compile(r"<base[\s/>]")),
    ("dynamic_import", re.compile(r"import\s*\(")),
    ("css_code", re.compile(r"expression\s*\(|-moz-binding|behavior\s*:")),
)
#: URL schemes that run code, matched with every ASCII whitespace and control
#: character removed (a browser strips tabs/newlines inside a URL and leading
#: C0 controls/spaces, so ``java&#9;script:`` is ``javascript:``).
_SCHEME_MARKER = re.compile(
    r"(?:javascript|vbscript|livescript|mocha):|data:(?:text/html|application/xhtml|text/xml|application/xml)"
)
_LINK_TAG = re.compile(r"<link[\s/>]")
_LINK_HINT = re.compile(r"import|prefetch|preload|prerender|preconnect")
_USE_TAG = re.compile(r"<(?:[a-z0-9_-]+:)?use[\s/>]")
_CONTROLS = re.compile(r"[\x00-\x20]+")


def active_content_markers(html: str) -> list[str]:
    """Names of the kinds of active content the raw ``html`` may hold —
    ``[]`` only when none of them appears in any spelling.

    Independent of :class:`_Collector` on purpose: the no-model approval
    rests on this, never on whether our parser found a script.
    """
    lowered = (html or "").lower()
    forms = (lowered, _html.unescape(lowered).lower())
    found: set[str] = set()
    for text in forms:
        for name, pattern in _TAG_MARKERS:
            if name not in found and pattern.search(text):
                found.add(name)
        if _SCHEME_MARKER.search(_CONTROLS.sub("", text)):
            found.add("script_url")
        if _LINK_TAG.search(text) and _LINK_HINT.search(text):
            found.add("link_hint")
        if _USE_TAG.search(text) and "data:" in text:
            found.add("svg_use_data")
    return sorted(found)


def raw_script_tag_count(html: str) -> int:
    """``<script`` start tags in the raw text, the way a browser's tokenizer
    finds them (case-insensitive, no entity decoding — a tag name is never
    an entity)."""
    return len(re.findall(r"<script(?=[\s/>]|$)", (html or "").lower()))


# ---------------------------------------------------------------------------
# code → findings
# ---------------------------------------------------------------------------

_GLOBALS = r"(?:window|self|top|parent|globalThis|document|opener|frames|content)"

#: Anything that reads the live-data helper or its credential.
_DATA_SOURCE = re.compile(
    r"(?<![\w$])Agnes\b|agnes:data|data-token|dataset\s*\.\s*token|"
    r"""['"`][^'"`\n]{0,200}/data(?:/|\?|['"`])"""
)

_LIT_ONE = r"""\s*(?:'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`[^`$\\]*`)\s*"""
_LITERAL = re.compile(rf"(?:{_LIT_ONE})(?:\+(?:{_LIT_ONE}))*")
_CONST = re.compile(rf"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*({_LIT_ONE})(?=[;,\n])")
#: A URL that never leaves the machine: a blob/object URL, a data: URL, a fragment.
_LOCAL_URL = re.compile(r"""\s*(?:URL\s*\.\s*createObjectURL\s*\(|['"`]\s*(?:data:|blob:|#))""")
#: Markup that makes an HTML-writing sink a navigation sink.
_LINK_MARKUP = re.compile(
    r"href|src\s*=|https?:|//|<\s*(?:a|meta|form|iframe|link|area|base|style)\b|http-equiv|refresh|url\(|@import|ping",
    re.IGNORECASE,
)
#: Markup that makes an HTML-writing sink a CODE generator: an injected
#: handler or script runs under ``'unsafe-inline'`` without ever having been
#: part of the reviewed document.
_CODE_MARKUP = re.compile(r"<\s*script\b|\bon[a-z]+\s*=|javascript:", re.IGNORECASE)

# (rule, pattern, argument mode). Argument mode: "assign" = the right-hand
# side of an assignment; "call" = the call's first argument; "call2" = its
# second; "callall" = every argument; "rest" = the expression after the
# match; "presence" = the capability itself is the finding (never "fixed").
_SINKS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "navigation_sink",
        re.compile(
            rf"(?<![\w$.])(?:{_GLOBALS}\s*\.\s*)*location"
            r"(?:\s*\.\s*(?:href|search|hash|pathname|host|hostname|protocol|port))?\s*=(?![=>])"
        ),
        "assign",
    ),
    ("navigation_sink", re.compile(r"\blocation\s*\.\s*(?:assign|replace)\s*\("), "call"),
    ("navigation_sink", re.compile(r"(?<![\w$.])open\s*\("), "call"),
    ("navigation_sink", re.compile(rf"(?<![\w$.]){_GLOBALS}\s*\.\s*open\s*\("), "call"),
    ("navigation_sink", re.compile(r"\bnavigation\s*\.\s*navigate\s*\("), "call"),
    (
        "navigation_sink",
        re.compile(r"\.\s*(?:href|action|formAction|ping|httpEquiv|srcdoc)\s*=(?![=>])"),
        "assign",
    ),
    (
        "navigation_sink",
        re.compile(r"(?<![\w$])(?:window\s*\.\s*)?name\s*=(?![=>])(?=[^;\n]*\+|[^;\n]*\$\{)"),
        "assign",
    ),
    (
        "navigation_sink",
        re.compile(
            r"""\.\s*setAttribute(?:NS)?\s*\(\s*(?:null\s*,\s*)?['"](?:href|action|formaction|ping|http-equiv|"""
            r"""content|srcdoc|xlink:href)['"]\s*,"""
        ),
        "rest",
    ),
    ("html_sink", re.compile(r"\.\s*(?:innerHTML|outerHTML)\s*\+?=(?![=>])"), "assign"),
    ("html_sink", re.compile(r"\.\s*insertAdjacentHTML\s*\("), "callall"),
    ("html_sink", re.compile(r"\bdocument\s*\.\s*write(?:ln)?\s*\("), "callall"),
    ("messaging_sink", re.compile(r"\.\s*postMessage\s*\("), "call"),
    # WebRTC: ICE/STUN/TURN traffic and data channels are NOT governed by
    # connect-src, so this is a real way off the page.
    ("webrtc_sink", re.compile(r"\b(?:webkit|moz)?RTC\w*\s*\(|\bcreateDataChannel\s*\("), "callall"),
    ("speculation_rules", re.compile(r"speculationrules", re.IGNORECASE), "presence"),
    (
        "generated_code",
        re.compile(r"""createElement(?:NS)?\s*\([^)]{0,80}['"]script['"]|\.\s*setAttribute\s*\(\s*['"]on[a-z]+['"]"""),
        "presence",
    ),
    ("download_sink", re.compile(r"\.\s*download\s*=(?![=>])"), "assign"),
    ("download_sink", re.compile(r"""\.\s*setAttribute\s*\(\s*['"]download['"]\s*,"""), "rest"),
    (
        "style_sink",
        re.compile(
            r"@import|\binsertRule\s*\(|\bnew\s+CSSStyleSheet\b|\.\s*replaceSync\s*\(|adoptedStyleSheets|"
            r"""createElement\s*\(\s*['"](?:link|style)['"]"""
        ),
        "presence",
    ),
    ("speech_sink", re.compile(r"\bspeechSynthesis\b|\bSpeechSynthesisUtterance\b"), "presence"),
    (
        "fresh_realm",
        re.compile(r"""createElement\s*\(\s*['"](?:iframe|frame|object|embed)['"]|about:blank"""),
        "presence",
    ),
    (
        "network_sink",
        re.compile(r"\bsendBeacon\s*\(|(?<![\w$.])fetch\s*\(|\bnew\s+(?:WebSocket|EventSource|Image)\s*\("),
        "callall",
    ),
    ("resource_sink", re.compile(r"\.\s*src\s*=(?![=>])"), "assign"),
)

_CLICK = re.compile(r"\.\s*(?:click|submit|requestSubmit)\s*\(\s*\)|dispatchEvent\s*\(\s*new\s+(?:Mouse|Pointer)Event")
_NAV_ELEMENT = re.compile(r"""createElement(?:NS)?\s*\([^)]{0,80}['"](?:meta|base|a|area|form)['"]""")

_OBFUSCATED_ACCESS = (
    re.compile(r"""\[\s*(['"`])[^'"`\n]{0,60}\1\s*\+\s*['"`]"""),
    re.compile(r"\[\s*(?:atob|btoa|String\s*\.\s*fromCharCode|unescape|decodeURIComponent|escape)\s*\("),
    re.compile(r"\[\s*\[[^\]\n]{0,200}\]\s*\.\s*join\s*\("),
    re.compile(r"""\.\s*split\s*\(\s*(['"])\1\s*\)\s*\.\s*reverse\s*\(\s*\)"""),
)
_ENCODING = re.compile(r"\b(?:atob|btoa|unescape|escape)\s*\(|String\s*\.\s*fromCharCode")
_ESCAPES = re.compile(r"\\x[0-9A-Fa-f]{2}|\\u[0-9A-Fa-f]{4}|\\u\{[0-9A-Fa-f]{1,6}\}")
_LONG_ENCODED = re.compile(r"""['"`][A-Za-z0-9+/=_\-]{256,}['"`]""")
_DYNAMIC_CODE = re.compile(
    r"(?<![\w$.])eval\s*\(|\bFunction\s*\(|\bset(?:Timeout|Interval)\s*\(\s*['\"`]|(?<![\w$.])import\s*\("
)
_COMPUTED_GLOBAL = re.compile(rf"""(?<![\w$.]){_GLOBALS}\s*\[\s*(?!['"`][\w$]+['"`]\s*\])""")
_REFLECTION = re.compile(
    r"\bReflect\s*\.\s*(?:get|apply|construct)\s*\(|constructor\s*\.\s*constructor|\[\s*['\"]constructor['\"]\s*\]"
)

_OPEN = "([{"
_CLOSE = ")]}"


def _skip_string(code: str, i: int) -> int:
    quote = code[i]
    i += 1
    while i < len(code):
        ch = code[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        if quote != "`" and ch == "\n":
            return i
        i += 1
    return i


def _expression(code: str, start: int, *, stop_at_comma: bool, limit: int = 600) -> str:
    """The expression starting at ``start``, up to the first ``;``/newline or
    unbalanced closer at depth 0 (and ``,`` when ``stop_at_comma``)."""
    depth = 0
    i = start
    end = min(len(code), start + limit)
    while i < end:
        ch = code[i]
        if ch in "'\"`":
            i = _skip_string(code, i)
            continue
        if ch in _OPEN:
            depth += 1
        elif ch in _CLOSE:
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (ch in ";\n" or (stop_at_comma and ch == ",")):
            break
        i += 1
    return code[start:i]


def _call_args(code: str, open_paren: int, limit: int = 1200) -> list[str]:
    """Top-level arguments of the call whose ``(`` is at ``open_paren``."""
    args: list[str] = []
    depth = 0
    i = open_paren + 1
    start = i
    end = min(len(code), open_paren + limit)
    while i < end:
        ch = code[i]
        if ch in "'\"`":
            i = _skip_string(code, i)
            continue
        if ch in _OPEN:
            depth += 1
        elif ch in _CLOSE:
            if depth == 0:
                args.append(code[start:i])
                return args
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(code[start:i])
            start = i + 1
        i += 1
    args.append(code[start:i])
    return args


#: The "argument" of a presence rule: never a fixed value.
_PRESENT = "\x00present"

#: Channels that stay on the reader's machine or the reader host (a download
#: is local, fetch/CSS are held to the host by the CSP, speech is audible
#: only): worth the model's attention, never a hard hit on their own.
_CAPPED_AT_MEDIUM = frozenset(
    {"resource_sink", "download_sink", "style_sink", "speech_sink", "fresh_realm", "network_sink"}
)
#: Channels that leave the page whatever else is true: at least ``medium``.
_FLOOR_MEDIUM = frozenset({"webrtc_sink"})


def _is_fixed(arg: str, consts: set[str]) -> bool:
    if arg == _PRESENT:
        return False
    text = arg.strip()
    if not text:
        return True
    if _LOCAL_URL.match(text):
        return True
    if text in consts:
        return True
    return bool(_LITERAL.fullmatch(text))


def _sink_argument(code: str, match: re.Match[str], mode: str) -> str:
    end = match.end()
    if mode == "presence":
        return _PRESENT
    if mode == "assign":
        return _expression(code, end, stop_at_comma=True)
    if mode == "none":
        return ""
    open_paren = end - 1 if code[end - 1] == "(" else code.find("(", end)
    if mode == "rest":
        # setAttribute('href', <value>): the match ends after the first comma.
        return _expression(code, end, stop_at_comma=True)
    if open_paren < 0:
        return ""
    args = _call_args(code, open_paren)
    if mode == "call":
        return args[0] if args else ""
    if mode == "call2":
        return args[1] if len(args) > 1 else ""
    return ",".join(args)


def _line_of(code: str, index: int, base_line: int) -> int:
    return base_line + code.count("\n", 0, index)


def _snippet(text: str, limit: int = 90) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _scan_segment(seg: Segment, *, doc_uses_data: bool, consts: set[str]) -> list[Finding]:
    code = seg.code
    out: list[Finding] = []
    seg_uses_data = bool(_DATA_SOURCE.search(code))

    def where(index: int) -> str:
        if seg.kind == "script":
            return f"{seg.where}, line {_line_of(code, index, seg.line)}"
        return seg.where

    for pattern in _OBFUSCATED_ACCESS:
        for m in pattern.finditer(code):
            out.append(
                Finding(
                    "high",
                    "obfuscated_global_access",
                    where(m.start()),
                    f"property name built at run time ({_snippet(code[m.start() : m.start() + 60])}) — "
                    "the way a navigation sink or the data helper is hidden from review",
                )
            )
            break

    for rule, pattern, mode in _SINKS:
        for m in pattern.finditer(code):
            arg = _sink_argument(code, m, mode)
            found = rule
            if rule == "html_sink":
                if _CODE_MARKUP.search(arg) and not _is_fixed(arg, consts):
                    found = "generated_code"
                elif not _LINK_MARKUP.search(arg):
                    continue  # markup without links or URLs (a table, a chart) carries nothing away
            if _is_fixed(arg, consts):
                continue
            if seg_uses_data:
                severity = "high"
            elif doc_uses_data:
                severity = "medium"
            else:
                severity = "low"
            if found in _CAPPED_AT_MEDIUM and severity == "high":
                severity = "medium"
            if found in _FLOOR_MEDIUM and severity == "low":
                severity = "medium"
            detail = "present" if arg == _PRESENT else f"with a computed value ({_snippet(arg, 70)})"
            out.append(
                Finding(
                    severity,
                    found,
                    where(m.start()),
                    f"{_snippet(m.group(0), 40)} {detail}"
                    + (" in code that reads the live-data helper" if seg_uses_data else ""),
                )
            )

    if doc_uses_data:
        for m in _CLICK.finditer(code):
            out.append(
                Finding(
                    "medium",
                    "programmatic_click",
                    where(m.start()),
                    "a script-triggered click/submit — navigates if the element's target was built from data",
                )
            )
            break
        for m in _NAV_ELEMENT.finditer(code):
            out.append(
                Finding(
                    "medium",
                    "navigating_element",
                    where(m.start()),
                    f"creates an element that can navigate ({_snippet(m.group(0), 60)})",
                )
            )
            break

    signal_rules = (
        ("encoding", _ENCODING, "an encoder/decoder — a common way to pack data into a URL or hide a string"),
        ("dynamic_code", _DYNAMIC_CODE, "dynamic code (blocked by the CSP, but a sign of hiding intent)"),
        ("computed_global", _COMPUTED_GLOBAL, "a global object indexed by a computed key"),
        ("reflection", _REFLECTION, "reflection/constructor access that can reach hidden properties"),
    )
    for rule, pattern, why in signal_rules:
        hit = pattern.search(code)
        if hit:
            out.append(Finding("medium", rule, where(hit.start()), why))
    escapes = _ESCAPES.findall(code)
    if len(escapes) >= 8:
        out.append(
            Finding("medium", "escape_sequences", seg.where, f"{len(escapes)} \\x/\\u escapes — text hidden in code")
        )
    long_hit = _LONG_ENCODED.search(code)
    if long_hit:
        out.append(
            Finding(
                "medium",
                "long_encoded_literal",
                where(long_hit.start()),
                f"a {len(long_hit.group(0)) - 2}-character encoded-looking string literal",
            )
        )
    return out


def scan_html(html: str) -> ScanResult:
    """Scan one version's HTML. See the module docstring."""
    segments, external, static, script_tags = _collect(html or "")
    all_code = "\n".join(s.code for s in segments)
    consts = {m.group(1) for m in _CONST.finditer(all_code)}
    obfuscated = any(p.search(all_code) for p in _OBFUSCATED_ACCESS)
    uses_data = bool(_DATA_SOURCE.search(all_code)) or obfuscated
    findings: list[Finding] = []
    for seg in segments:
        findings += _scan_segment(seg, doc_uses_data=uses_data, consts=consts)
    findings += static
    seen: set[tuple[str, str, str]] = set()
    unique: list[Finding] = []
    order = {s: i for i, s in enumerate(SEVERITIES)}
    for f in sorted(findings, key=lambda f: order.get(f.severity, 9)):
        key = (f.severity, f.rule, f.where)
        if key in seen:
            continue
        seen.add(key)
        unique.append(f)
    return ScanResult(
        segments=segments,
        external_scripts=external,
        findings=unique[:_MAX_FINDINGS],
        uses_data=uses_data,
        script_tags=script_tags,
        active_markers=active_content_markers(html or ""),
    )


__all__ = ["Finding", "ScanResult", "Segment", "active_content_markers", "raw_script_tag_count", "scan_html"]
