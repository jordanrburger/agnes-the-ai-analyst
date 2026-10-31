"""Deploy-time exposure scan for hosted data apps (warn-first, #1946).

**Static match, not proof.** Like `src/store_guardrails/static_scan.py`,
this is substring/regex pattern matching over the target commit's tree, not
a JS/Python interpreter — it is signal for a human (or an operator's
`data_apps.deploy_checks: block` policy) to look twice, not a security
boundary. An author willing to obfuscate a call, or route a value through a
helper this module can't trace, trivially slips past it; the payoff is
catching the common, unintentional mistake (a static file server rooted at
the project checkout, the whole environment echoed into a response) before
it ships, not detecting a determined adversary.

``check_tree`` is the pure, unit-testable core: a mapping of repo-relative
path -> decoded text in, a :class:`CheckReport` out, never raising.
``check_git_ref`` is the thin git-reading wrapper `app/api/data_apps.py`
calls, via ``src.data_apps.git_repos.read_tree``.

v1 scope, deliberately narrow (revisit once the false-positive rate is
known from real deploys):

- DA005 matches only the PLATFORM credentials, by name: the two injected
  environment variables ``AGNES_TOKEN`` and ``AGNES_VIEWER_SECRET``, and the
  per-request viewer data token — which is NOT an env var but arrives as the
  ``X-Agnes-Viewer-Token`` request header (matched case-insensitively as the
  header name, plus the ``AGNES_VIEWER_TOKEN`` spelling an author might copy
  it into). Per-app secret names are NOT scanned (arbitrary secret values
  are far noisier to match safely). ``secret_names`` is still accepted on
  both entry points so a v2 that does scan them is an additive change to the
  rule body only.
- No persistence of findings, no admin/UI surface, no schema/migration —
  a finding lives for exactly one deploy request's response + audit row.
"""

from __future__ import annotations

import logging
import re
from bisect import bisect_left
from collections.abc import Callable, Mapping, Sequence
from typing import TypedDict

logger = logging.getLogger(__name__)


class Finding(TypedDict):
    """One deploy-check finding — a rule id, where it fired, and why."""

    rule_id: str  # "DA001".."DA006"
    severity: str  # "warn" | "info"
    message: str
    file: str
    line: int
    snippet: str
    doc_url: str


class CheckReport(TypedDict):
    """Result of scanning one commit's tree."""

    status: str  # "pass" | "warn" | "skipped"
    findings: list[Finding]
    rules_run: list[str]
    files_scanned: int
    skipped: str | None


# Per-file cap — mirrors the idea (and, not by accident, the number) of
# `store_guardrails/static_scan.py`'s `_MAX_FILE_BYTES`. A huge generated
# bundle is never where a hand-written exposure bug lives.
_MAX_FILE_BYTES = 256 * 1024

_SKIP_DIR_NAMES = {"node_modules", "dist", "build"}

_JS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
_CODE_EXTS = _JS_EXTS + (".py",)

_ALL_RULE_IDS: tuple[str, ...] = ("DA001", "DA002", "DA003", "DA004", "DA005", "DA006")


def _finding(rule_id: str, severity: str, message: str, *, path: str, lineno: int, line: str) -> Finding:
    return Finding(
        rule_id=rule_id,
        severity=severity,
        message=message,
        file=path,
        line=lineno,
        snippet=line.strip()[:200],
        doc_url="/documentation/data-apps#the-deploy-check",
    )


def _ext(path: str) -> str:
    dot = path.rfind(".")
    slash = path.rfind("/")
    return path[dot:].lower() if dot > slash else ""


def _is_skipped_path(path: str) -> bool:
    parts = path.split("/")
    if any(part in _SKIP_DIR_NAMES for part in parts[:-1]):
        return True
    basename = parts[-1]
    return basename == "package-lock.json" or basename.endswith(".min.js")


def _is_nginx_conf(path: str) -> bool:
    return path.startswith("keboola-config/nginx/") and path.endswith(".conf")


# ---------------------------------------------------------------------------
# Shared, paren/bracket-depth-aware text helpers (single-line only — this is
# deliberately not a JS/Python parser, see the module docstring).
# ---------------------------------------------------------------------------


def _scan_value(line: str, start: int) -> str:
    """Text from `start` to the next top-level `,`/closing bracket.

    Tracks `([{`/`)]}` depth so a nested call in the value itself — e.g.
    `os.getcwd()` as a kwarg value, or `path.join(a, b)` as a positional
    arg — doesn't truncate at its OWN inner punctuation.
    """
    depth = 0
    n = len(line)
    i = start
    while i < n:
        ch = line[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        i += 1
    return line[start:i]


def _split_top_level_args(text: str) -> list[str]:
    """Split a call's argument-list text on top-level commas."""
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in text:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# Two more pattern shapes shared by several rules below, replacing regexes
# that were quadratic or cubic on a pushed file — an app owner's own text,
# scanned inline on the request that deploys it (`deploy_data_app`, an
# `async def` route: `re` holds the GIL for the whole match, so a slow one
# stalls every request this process is serving; security playbook, section 5).
# ---------------------------------------------------------------------------


def _all_occurrences(hay: str, needle: str) -> list[int]:
    """Every start index of the literal `needle` in `hay`, in order."""
    out: list[int] = []
    at = hay.find(needle)
    while at != -1:
        out.append(at)
        at = hay.find(needle, at + 1)
    return out


def _opener_reaches_target_before_close(
    hay: str, opener_re: re.Pattern[str], target_positions: list[int], paren_positions: list[int]
) -> bool:
    """True when some match of `opener_re` in `hay` is followed by one of
    `target_positions` before the next `)` (or before the end of `hay`, if there is none).

    This is what `opener[^)]*target` asked with a regex — an opener whose own window never
    reaches a `)` rescans to the end of `hay` on every attempt, and a `hay` made of such
    openers is quadratic. `target_positions` and `paren_positions` are computed once,
    ascending, so every opener asks "what's the next one at or after here" by bisection
    instead of a fresh scan, and the search stops at the first opener that works.
    """
    if not target_positions:
        return False
    start = 0
    while True:
        m = opener_re.search(hay, start)
        if m is None:
            return False
        after = m.end()
        i = bisect_left(target_positions, after)
        if i < len(target_positions):
            j = bisect_left(paren_positions, after)
            paren_pos = paren_positions[j] if j < len(paren_positions) else None
            if paren_pos is None or paren_pos > target_positions[i]:
                return True
        start = m.start() + 1


def _lazy_capture(after_head: str, *, semicolon: bool, min_ws: int) -> str | None:
    """What `\\s*(.+?)\\s*$`, `\\s+(.+?);?\\s*$` or `\\s*(.+?);?\\s*$` captures from
    `after_head` — `min_ws=1` for the `\\s+` shape, `0` for `\\s*`; `semicolon=True` adds
    the optional trailing `;` the second and third shapes have.

    The lazy body and the whitespace (and the optional `;`) around it can all claim the
    same characters, which is what made the original quadratic: every position of a long
    run of whitespace was tried against every position left in it. There is only one
    resolution once you don't have to arrive at it by backtracking — the leading run of
    `min_ws`-or-more whitespace is skipped (all of it, unless that would leave nothing for
    the body, in which case it keeps back exactly one character), what's left is trimmed of
    trailing whitespace, and one trailing `;` is trimmed too, UNLESS that would leave the
    body empty (the body needs at least one character, same as `.+?` does).

    Every caller passes one line of `str.splitlines()` output (never a raw file), which is
    the only thing that makes treating every whitespace character alike safe: `.+?` (no
    `re.DOTALL`) excludes just `\\n` specifically, not whitespace generally, but a line from
    `splitlines()` can never contain a `\\n` — or any of the other nine characters it also
    splits on — for the distinction to matter.
    """
    w = 0
    while w < len(after_head) and after_head[w].isspace():
        w += 1
    if w < min_ws:
        return None
    if w == len(after_head):
        return None if w == min_ws else after_head[-1:]
    body = after_head[w:]
    last = len(body) - 1
    while body[last].isspace():
        last -= 1
    if semicolon and body[last] == ";":
        return body[:last] if last >= 1 else body[:1]
    return body[: last + 1]


def _first_lazy_capture(line: str, head_re: re.Pattern[str], *, semicolon: bool, min_ws: int) -> str | None:
    """`_lazy_capture` after the first (leftmost, per `.search` semantics) occurrence of
    `head_re` in `line` whose remainder actually yields a value — a marker that occurs more
    than once on one line is vanishingly rare, but `.search` (unlike `.match`) does not stop
    at the first occurrence if what follows it can't satisfy the rest of the pattern."""
    for m in head_re.finditer(line):
        value = _lazy_capture(line[m.end() :], semicolon=semicolon, min_ws=min_ws)
        if value is not None:
            return value
    return None


# ---------------------------------------------------------------------------
# DA001 — static root exposure (Node)
# ---------------------------------------------------------------------------

_DA001_CALL_RE = re.compile(r"(?:express\.static|serveStatic)\s*\(")
#: `fastify.register(...static` — was `re.compile(r"fastify\.register\([^)]*static",
#: re.IGNORECASE)`, applied with `.search`: an opener whose `[^)]*` window never reaches a
#: `)` rescans the rest of the line looking for "static" on every attempt, so a line made of
#: such openers (255 KB of them, no `)` or "static" anywhere) is quadratic. Two IGNORECASE
#: LITERAL patterns (still safe — no unbounded quantifier) find every opener and every
#: "static" once; `_opener_reaches_target_before_close` does the rest. `str.lower()` is not
#: a substitute here: it does not fold `İ`/`ı` onto `i` or `ſ` onto `s` the way
#: `re.IGNORECASE` does (security playbook, section 5).
_DA001_FASTIFY_OPENER_RE = re.compile(re.escape("fastify.register("), re.IGNORECASE)
_DA001_STATIC_WORD_RE = re.compile(re.escape("static"), re.IGNORECASE)
_DA001_IDENTIFIER_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_DA001_PATH_CALL_RE = re.compile(r"path\.(?:join|resolve)\s*\(")
_DA001_ANCHORS = {"__dirname", "process.cwd()"}
_DA001_ROOT_MARKERS = {".", "/", "/app", ".."}


def _fastify_static_registration(line: str) -> bool:
    statics = [m.start() for m in _DA001_STATIC_WORD_RE.finditer(line)]
    parens = _all_occurrences(line, ")")
    return _opener_reaches_target_before_close(line, _DA001_FASTIFY_OPENER_RE, statics, parens)


#: `^\s*(?:const|let|var)\s+IDENT\s*=` — the deterministic part of what used to be one
#: pattern ending `\s*=\s*(.+?);?\s*$` (see `_lazy_capture`), compiled fresh per identifier
#: since IDENT varies; the `\s+`/`\s*` here only ever have one viable length (IDENT is a
#: fixed, non-whitespace literal right after), so — unlike the tail — they need no special
#: handling.
_DA001_IDENTIFIER_HEAD_TMPL = r"^\s*(?:const|let|var)\s+{}\s*="


def _resolve_same_file_identifier(raw_arg: str, lines: list[str]) -> str:
    """`const X = <expr>;` single-assignment lookup for a bare identifier
    argument — e.g. the scaffold's `express.static(distDir)`. Anything that
    isn't a bare identifier (a call, a member access, a literal) is
    returned unchanged; only ONE same-file assignment is ever consulted, no
    cross-file/import resolution (see module docstring: no interpreter)."""
    if not _DA001_IDENTIFIER_RE.match(raw_arg):
        return raw_arg
    head_re = re.compile(_DA001_IDENTIFIER_HEAD_TMPL.format(re.escape(raw_arg)))
    for line in lines:
        m = head_re.match(line)
        if not m:
            continue
        value = _lazy_capture(line[m.end() :], semicolon=True, min_ws=0)
        if value is not None:
            return value.strip()
    return raw_arg


def _classify_static_root_arg(expr: str) -> bool:
    """True ("safe") when `expr` resolves to a specifically-named
    subdirectory rather than the project root, an ancestor of it, or the
    bare current/working directory.

    The decisive signal is the LAST path segment of the (possibly
    `path.join`/`path.resolve`-wrapped) expression: ending on a plain name
    scopes the served root to exactly that folder no matter how many `..`
    hops preceded it (that's what makes the scaffold's own
    `path.resolve(__dirname, "..", "..", "dist")` safe — it always serves
    `dist/`, never an ancestor's whole tree); ending on `..`, `.`, `/`,
    `/app`, or being the bare anchor alone serves an entire directory
    verbatim, which is the actual exposure.
    """
    expr = expr.strip()
    if not expr:
        return False

    m = _DA001_PATH_CALL_RE.match(expr)
    if m:
        if not expr.endswith(")"):
            return False  # can't confidently parse a multi-line/malformed call
        tokens = _split_top_level_args(expr[m.end() : -1])
    else:
        tokens = [expr]

    if tokens and tokens[0] in _DA001_ANCHORS:
        tokens = tokens[1:]
    if not tokens:
        return False  # the anchor alone (or nothing left) — serves it whole

    last = tokens[-1].strip("'\"`")
    return last not in _DA001_ROOT_MARKERS


def _check_da001(path: str, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        m = _DA001_CALL_RE.search(line)
        if m:
            open_paren = line.index("(", m.start())
            raw_arg = _scan_value(line, open_paren + 1).strip()
            expr = _resolve_same_file_identifier(raw_arg, lines)
            if not _classify_static_root_arg(expr):
                findings.append(
                    _finding(
                        "DA001",
                        "warn",
                        f"Static file server root ({raw_arg!r}) resolves at or above the "
                        "project root — scope it to a specific built-assets subdirectory.",
                        path=path,
                        lineno=lineno,
                        line=line,
                    )
                )
        elif _fastify_static_registration(line):
            findings.append(
                _finding(
                    "DA001",
                    "warn",
                    "fastify.register(...) registers a static plugin — verify its `root` "
                    "option is a specific built-assets subdirectory, not the project root.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# DA002 — static root exposure (Python)
# ---------------------------------------------------------------------------

#: The deterministic part of what used to be one pattern ending `\s*=\s*(.+?)\s*$` — see
#: `_lazy_capture` for why that tail is now a walk instead of a regex.
_DA002_STATIC_FOLDER_HEAD_RE = re.compile(r"app\.static_folder\s*=")
_DA002_BAD_VALUES = {".", "os.getcwd()", "Path(__file__).parent", "/app", ".."}


def _da002_bad_value(raw: str) -> bool:
    return raw.strip().strip("'\"").rstrip(",").strip() in _DA002_BAD_VALUES


def _check_da002(path: str, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        value: str | None = None
        idx = line.find("StaticFiles(")
        if idx != -1:
            kw_idx = line.find("directory=", idx)
            if kw_idx != -1:
                value = _scan_value(line, kw_idx + len("directory="))
        if value is None:
            idx = line.find("send_from_directory(")
            if idx != -1:
                value = _scan_value(line, idx + len("send_from_directory("))
        if value is None:
            value = _first_lazy_capture(line, _DA002_STATIC_FOLDER_HEAD_RE, semicolon=False, min_ws=0)
        if value is not None and _da002_bad_value(value):
            findings.append(
                _finding(
                    "DA002",
                    "warn",
                    f"Static file directory ({value.strip()!r}) resolves to the project root "
                    "or the whole working directory — scope it to a built-assets subdirectory.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# DA003 — nginx root/alias
# ---------------------------------------------------------------------------

#: The deterministic part of what used to be one pattern ending `\s+(.+?);?\s*$` — see
#: `_lazy_capture` for why that tail is now a walk instead of a regex.
_DA003_DIRECTIVE_HEAD_RE = re.compile(r"^\s*(root|alias)")
_DA003_AUTOINDEX_RE = re.compile(r"^\s*autoindex\s+on\s*;?\s*$")
_DA003_SINGLE_SEGMENT_RE = re.compile(r"^/[^/]+$")


def _da003_bad_target(raw_target: str) -> bool:
    value = raw_target.strip().rstrip(";").strip()
    if value in ("/", "/app"):
        return True
    return bool(_DA003_SINGLE_SEGMENT_RE.match(value))  # "/xxx" — no nested subdirectory


def _check_da003(path: str, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        m = _DA003_DIRECTIVE_HEAD_RE.match(line)
        value = _lazy_capture(line[m.end() :], semicolon=True, min_ws=1) if m else None
        if value is not None and _da003_bad_target(value):
            findings.append(
                _finding(
                    "DA003",
                    "warn",
                    f"nginx `{m.group(1)}` serves {value.strip()!r} — scope it to a named "
                    "subdirectory of built assets.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
        elif _DA003_AUTOINDEX_RE.match(line):
            findings.append(
                _finding(
                    "DA003",
                    "warn",
                    "nginx `autoindex on` lists directory contents to any visitor.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# DA004 — whole-environment serialization
# ---------------------------------------------------------------------------

_DA004_JS_PATTERNS = (
    re.compile(r"res\.(?:json|send)\(\s*process\.env"),
    re.compile(r"JSON\.stringify\(\s*process\.env"),
    re.compile(r"\{\s*\.\.\.\s*process\.env"),
)
_DA004_PY_PATTERNS = (
    re.compile(r"jsonify\(\s*dict\(\s*os\.environ\s*\)\s*\)"),
    re.compile(r"return\s+dict\(\s*os\.environ\s*\)"),
    re.compile(r"return\s+str\(\s*os\.environ\s*\)"),
)


def _check_da004(path: str, lines: list[str]) -> list[Finding]:
    patterns = _DA004_JS_PATTERNS if _ext(path) in _JS_EXTS else _DA004_PY_PATTERNS
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        if any(rx.search(line) for rx in patterns):
            findings.append(
                _finding(
                    "DA004",
                    "warn",
                    "The whole process environment appears to be serialized into a response "
                    "— every injected secret (AGNES_TOKEN included) would leak.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# DA005 — injected-credential echo (platform names only, see module docstring)
# ---------------------------------------------------------------------------

# The credentials the platform hands a container: two ENV VARS — its
# owner-scoped service token (`AGNES_TOKEN`) and the per-app key it verifies
# the proxy's viewer assertion with (`AGNES_VIEWER_SECRET`) — and the
# per-request viewer data token, which is a REQUEST HEADER
# (`X-Agnes-Viewer-Token`), not an env var: the header NAME is matched
# case-insensitively (Express reads it as `req.header("x-agnes-viewer-token")`),
# and `AGNES_VIEWER_TOKEN` is only the constant name an author is likely to
# copy the value into. Echoing any of them hands a live credential to whoever
# can open the app.
_DA005_SECRET_NAMES: tuple[str, ...] = ("AGNES_TOKEN", "AGNES_VIEWER_SECRET", "AGNES_VIEWER_TOKEN")
_DA005_HEADER_RE = re.compile(r"x-agnes-viewer-token", re.IGNORECASE)

# JS/Python sinks are kept separate rather than one combined alternation:
# `return {` is Flask's bare-dict-response idiom (`return {...}, 200`) — in
# a JS/TS file `return {...}` is an ordinary function return with nothing to
# do with an HTTP response (Express answers via `res.*`, never `return`), so
# applying it there would flag the scaffold's own `authHeaders()` helper for
# building an OUTBOUND request header out of AGNES_TOKEN.
_DA005_JS_SINK_RE = re.compile(r"res\.(?:json|send|write)\(")
_DA005_PY_SINK_RE = re.compile(r"jsonify\(|return\s*\{")


def _check_da005(path: str, lines: list[str]) -> list[Finding]:
    sink_re = _DA005_JS_SINK_RE if _ext(path) in _JS_EXTS else _DA005_PY_SINK_RE
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        if not sink_re.search(line):
            continue
        hit = next((n for n in _DA005_SECRET_NAMES if n in line), None)
        if hit is None and _DA005_HEADER_RE.search(line):
            hit = "X-Agnes-Viewer-Token"
        if hit is not None:
            findings.append(
                _finding(
                    "DA005",
                    "warn",
                    f"{hit} appears on a line with a response call — verify the injected "
                    "credential is never echoed back to a caller.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# DA006 — debug mode (info)
# ---------------------------------------------------------------------------

#: `app.run(...debug=True)` — was `re.compile(r"app\.run\([^)]*\bdebug\s*=\s*True")`, the
#: same `opener[^)]*target` shape as the fastify pattern above (30,000 openers with no `)`
#: anywhere: 16.5 s). `_DA006_DEBUG_TRUE_RE` on its own is safe to `finditer` over the whole
#: line — `\bdebug\s*=\s*True` has no unbounded piece that can hand characters to a
#: neighbour — only the enclosing `[^)]*` rescan was the problem.
_DA006_APP_RUN_OPENER_RE = re.compile(r"app\.run\(")
_DA006_DEBUG_TRUE_RE = re.compile(r"\bdebug\s*=\s*True")
_DA006_PATTERNS = (
    re.compile(r"\bFLASK_DEBUG\b"),
    re.compile(r"res\.(?:json|send)\(\s*(?:err|error)\s*\)"),
)


def _debug_true_call(line: str) -> bool:
    debugs = [m.start() for m in _DA006_DEBUG_TRUE_RE.finditer(line)]
    parens = _all_occurrences(line, ")")
    return _opener_reaches_target_before_close(line, _DA006_APP_RUN_OPENER_RE, debugs, parens)


def _check_da006(path: str, lines: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for lineno, line in enumerate(lines, start=1):
        if _debug_true_call(line) or any(rx.search(line) for rx in _DA006_PATTERNS):
            findings.append(
                _finding(
                    "DA006",
                    "info",
                    "Debug mode or a raw-error response detected — avoid shipping a verbose "
                    "stack trace or the framework debugger to production.",
                    path=path,
                    lineno=lineno,
                    line=line,
                )
            )
    return findings


_RuleChecker = Callable[[str, list[str]], list[Finding]]
_RulePredicate = Callable[[str, str], bool]
_RULE_TABLE: tuple[tuple[str, _RulePredicate, _RuleChecker], ...] = (
    ("DA001", lambda ext, path: ext in _JS_EXTS, _check_da001),
    ("DA002", lambda ext, path: ext == ".py", _check_da002),
    ("DA003", lambda ext, path: _is_nginx_conf(path), _check_da003),
    ("DA004", lambda ext, path: ext in _CODE_EXTS, _check_da004),
    ("DA005", lambda ext, path: ext in _CODE_EXTS, _check_da005),
    ("DA006", lambda ext, path: ext in _CODE_EXTS, _check_da006),
)


def skipped_report(reason: str) -> CheckReport:
    """A `CheckReport` for "there was nothing to scan" — an external repo
    (source never reaches Agnes) today; a future unscannable-tree case
    later. Exported so `app/api/data_apps.py` builds the exact same shape
    for its own skip branches rather than hand-rolling the dict."""
    return CheckReport(status="skipped", findings=[], rules_run=[], files_scanned=0, skipped=reason)


def check_tree(files: Mapping[str, str], *, secret_names: Sequence[str] = ()) -> CheckReport:
    """Scan already-read file contents. Pure, never raises — an unexpected
    failure degrades to a `skipped` report rather than 500ing the deploy
    request it's called from.

    `secret_names` is accepted (v2 additivity, see module docstring) and
    currently unused by every rule.
    """
    del secret_names  # v1: DA005 matches only the platform names in _DA005_SECRET_NAMES
    try:
        findings: list[Finding] = []
        files_scanned = 0
        for path in sorted(files):
            content = files[path]
            if _is_skipped_path(path) or len(content.encode("utf-8", errors="ignore")) > _MAX_FILE_BYTES:
                continue
            files_scanned += 1
            ext = _ext(path)
            lines = content.splitlines()
            for rule_id, predicate, checker in _RULE_TABLE:
                if not predicate(ext, path):
                    continue
                try:
                    findings.extend(checker(path, lines))
                except Exception:
                    logger.warning("deploy_check rule %s failed on %s", rule_id, path, exc_info=True)
        return CheckReport(
            status="warn" if findings else "pass",
            findings=findings,
            rules_run=list(_ALL_RULE_IDS),
            files_scanned=files_scanned,
            skipped=None,
        )
    except Exception:
        logger.warning("deploy_check.check_tree failed", exc_info=True)
        return skipped_report("internal_error")


def check_git_ref(slug: str, ref: str, *, secret_names: Sequence[str] = ()) -> CheckReport:
    """`check_tree` over the tree at `ref` in app `slug`'s bare repo."""
    from src.data_apps.git_repos import read_tree

    try:
        files = read_tree(slug, ref, max_bytes=_MAX_FILE_BYTES)
    except Exception:
        logger.warning("deploy_check.check_git_ref: read_tree failed for %s@%s", slug, ref, exc_info=True)
        return skipped_report("read_error")
    return check_tree(files, secret_names=secret_names)
