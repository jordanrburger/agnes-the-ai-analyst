#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

PROTO_PREFIX = "proto/"
PROTOTYPE = "prototype"
IMPLEMENTATION = "implementation"
SCRIPTS = ".claude/skills/verify-agnes-app/scripts"
SKILL = ".claude/skills/agnes-ui-flow/SKILL.md"
SCRIPT = "scripts/dev/ui_flow.py"
UI_ROOTS = ("web/src/", "app/web/templates/", "app/web/static/")
NOT_UI_PREFIXES = ("app/web/static/vendor/", "app/web/static/icons/", "web/src/api/")
NOT_UI_SUFFIXES = (".test.ts", ".test.tsx", ".stories.tsx", ".stories.ts", "routeTree.gen.ts", "schema.d.ts", ".md")
PATTERNS_PREFIX = "web/src/patterns/"
PATTERN_SOURCE_SUFFIXES = (".tsx", ".ts", ".css")
PATTERN_CHECK_MARKERS = (".test.", ".stories.")
PATTERN_VOCABULARY = "statusWords.ts"
SHARED_UI_PREFIXES = (PATTERNS_PREFIX, "web/ux-exemptions.json", "app/web/static/css/design-tokens.css")
PROTECTED_PREFIXES = (
    ".claude/rules/",
    "docs/ux-principles/",
    "scripts/dev/ui_review_gate.py",
    "scripts/dev/ui_flow.py",
    "scripts/dev/prototype_mode.py",
    "scripts/dev/pre_pr_guards.py",
    "scripts/verify_syncmap.py",
    "scripts/codex_hook.py",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/agents/",
    ".claude/commands/prototype.md",
    ".claude/skills/agnes-ui-flow/",
    ".claude/skills/verify-agnes-app/scripts/",
    ".codex/hooks.json",
    ".codex/agents/",
    *SHARED_UI_PREFIXES,
)
BASE_CANDIDATES = ("origin/main", "main", "origin/HEAD", "@{upstream}")
BEFORE_LABEL = "before"
AFTER_PREFIX = "after-"
NOTES = {PROTOTYPE: "handoff.md", IMPLEMENTATION: "checked.md"}
REVIEWER = "agnes-app-reviewer"
REVIEWER_NAMES = (REVIEWER, "agnes-prototype-reviewer")
REVIEW_MIN_CHARS = 200
REVIEW_SIGNATURE = re.compile(rf"reviewer: (?:{'|'.join(REVIEWER_NAMES)}) stamp=(\S+)\n")
NOTE_FIELDS = (
    "Open:",
    "Try:",
    "Simulated:",
    "Known defects:",
    "Existing defects:",
    "Questions:",
    "Proposals:",
)
FIT_FIELDS = ("Checked:", "Conflict:")
STATE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
STATE_LINE = re.compile(r"^\s*(?:-\s+)?([^:\s]+):\s+(.+?)\s*$")
STEP_FLAGS = ("--click", "--press", "--fill")
LOOK_VALUE_FLAGS = ("--click", "--press", "--fill", "--wait", "--frame", "--as", "--widths", "--themes", "--browser")
INTERACTIVE = re.compile(
    r"\bon(?:Click|Press|Select|OpenChange|Submit|KeyDown)\b"
    r"|<(?:Popover|Dialog|Modal|Menu|DropdownMenu|Sheet|Drawer|Tooltip|Tabs|Collapsible|Disclosure|Select|Combobox)\b"
)
NONE_VALUE = re.compile(r"^\s*(none|nothing)\b", re.IGNORECASE)
NO_DEFECTS = re.compile(r"^\s*none\.?\s*$", re.IGNORECASE)
SETUP_SEPARATOR = " # "
FINDING_ID = re.compile(r"^[ \t]*(?:[-*|][ \t]*)?\**(F\d+)\b", re.MULTILINE)
NO_FINDINGS = re.compile(r"^Findings:\s*none\b", re.IGNORECASE | re.MULTILINE)
ACCEPTED = re.compile(r"\baccepted by \S+", re.IGNORECASE)
OWNER_CHANGED = re.compile(r"^\s*owner changed\b", re.IGNORECASE)
NO_DECISION = re.compile(r"^\s*(?:\(|\[|<|$)|\b(?:waiting|pending|tbd|todo|undecided)\b", re.IGNORECASE)
BASE_CONFIG_KEY = "agnesprotobase"
SKIP_CONFIG_KEY = "agnesuiflowskip"
TOOLING_CONFIG_KEY = "agnesuiflowtooling"
ARTIFACT_CONFIG_KEY = "agnesprototypeartifact"
PUBLISHED_CONFIG_KEY = "agnesprototypepublished"
ARTIFACT_STORE = "prototype/artifact.json"
ARTIFACT_ANSWERS = ("asked", "declined")
ARTIFACT_STATES = {
    "unasked": "not asked yet; the end of this round asks the person once",
    "asked": "asked, waiting for the person's answer; not asked again",
    "declined": "declined; nothing is published and the person is not asked again",
    "published": "approved, and this round is published",
    "stale": "approved, and the prototype changed since it was last published",
}
ARTIFACT_QUESTION = (
    "Shall I save this prototype as a private artifact on the dev instance, so you have a link to share? "
    "Later rounds would then update the same link without asking again."
)
SAVED_WORK_SUBJECT = "chore: save work in progress before prototype"
FAILED_CAPTURE_SUFFIX = "-failed.png"
OPEN_LINK = re.compile(r"^Open:\s*http://127\.0\.0\.1:(\d+)(/\S*)", re.MULTILINE)
SCREENSHOTS_ENOUGH = re.compile(r"^Screenshots are enough:\s*yes\b", re.IGNORECASE | re.MULTILINE)
NOT_COMPLETE = "UI flow not complete:"
MAX_HOLDS = 3
MAX_REVIEW_ROUNDS = {PROTOTYPE: 2, IMPLEMENTATION: 3}
ROUNDS = "review-rounds"
FULL_REVIEW = "review-full.md"
VERIFY_LINE = "Verify fixes of"
VERIFIED = re.compile(r"^Verified (F\d+):\s*(fixed\b)?", re.MULTILINE | re.IGNORECASE)
FINDINGS_LINE = re.compile(r"^Findings:(.*)$", re.MULTILINE)
DECLARED_ID = re.compile(r"\bF\d+\b")
INVENTORY_PREFIX = "inventory-"
LISTED_PATHS = 8


class GateError(RuntimeError):
    pass


@dataclass(frozen=True)
class Sandbox:
    port: int | None
    run_dir: Path | None
    problem: str | None = None
    branch: str = ""
    since: float = 0.0


@dataclass(frozen=True)
class Todo:
    code: str
    text: str


@dataclass(frozen=True)
class State:
    id: str
    path: str
    args: tuple[str, ...]
    setup: str = ""

    @property
    def label(self) -> str:
        digest = hashlib.sha256("\0".join((*self.args, self.setup)).encode()).hexdigest()[:8]
        return f"{AFTER_PREFIX}{self.id}-{digest}"

    @property
    def has_step(self) -> bool:
        return any(arg.split("=", 1)[0] in STEP_FLAGS for arg in self.args)

    @property
    def command(self) -> str:
        return f"{SCRIPTS}/look.sh --label {self.label} {shlex.join(self.args)}"


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def _git_required(root: Path, *args: str) -> str:
    out = _git(root, *args)
    if out is None:
        raise GateError(f"`git {' '.join(args)}` failed in {root}")
    return out


def branch_of(root: Path) -> str:
    return (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()


def is_prototype_branch(root: Path) -> bool:
    return branch_of(root).startswith(PROTO_PREFIX)


def mode_of(root: Path) -> str:
    return PROTOTYPE if is_prototype_branch(root) else IMPLEMENTATION


def is_ui_path(rel: str) -> bool:
    return rel.startswith(UI_ROOTS) and not rel.startswith(NOT_UI_PREFIXES) and not rel.endswith(NOT_UI_SUFFIXES)


def branch_values(root: Path, key: str) -> list[str]:
    out = _git(root, "config", "--get-all", f"branch.{branch_of(root)}.{key}") or ""
    return [line for line in out.splitlines() if line.strip()]


@dataclass(frozen=True)
class Skip:
    path: str
    digest: str
    reason: str


def skipped(root: Path) -> dict[str, Skip]:
    skips: dict[str, Skip] = {}
    for value in branch_values(root, SKIP_CONFIG_KEY):
        parts = value.split("\t", 2)
        if len(parts) == 3:
            skips[parts[0]] = Skip(parts[0], parts[1], parts[2])
    return skips


def content_digest(root: Path, rel: str) -> str:
    try:
        return hashlib.sha256((root / rel).read_bytes()).hexdigest()
    except OSError:
        return "missing"


def valid_skips(root: Path) -> dict[str, Skip]:
    return {path: skip for path, skip in skipped(root).items() if skip.digest == content_digest(root, path)}


def tooling_reason(root: Path) -> str | None:
    values = branch_values(root, TOOLING_CONFIG_KEY)
    return values[-1] if values else None


def is_existing_pattern_source(root: Path, rel: str) -> bool:
    name = rel[len(PATTERNS_PREFIX) :]
    is_source = (
        rel.startswith(PATTERNS_PREFIX)
        and "/" not in name
        and name.endswith(PATTERN_SOURCE_SUFFIXES)
        and not any(marker in name for marker in PATTERN_CHECK_MARKERS)
        and name != PATTERN_VOCABULARY
    )
    return (
        is_source
        and (root / rel).is_file()
        and bool(_git(root, "rev-parse", "--verify", "--quiet", f"{base_of(root)}:{rel}"))
    )


def protected_in(root: Path, mode: str, paths: list[str], ui_work: bool) -> list[str]:
    if mode == PROTOTYPE:
        return [p for p in paths if p.startswith(PROTECTED_PREFIXES) and not is_existing_pattern_source(root, p)]
    if not ui_work or tooling_reason(root) is not None:
        return []
    return [p for p in paths if p.startswith(PROTECTED_PREFIXES) and not p.startswith(SHARED_UI_PREFIXES)]


def read_record(path: Path) -> str:
    try:
        info = path.lstat()
    except OSError:
        return ""
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        return ""
    try:
        return path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return ""


def launched_sandbox(root: Path) -> Sandbox | None:
    try:
        result = subprocess.run(
            [str(root / SCRIPTS / "port.sh"), "--record-file"], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    record = Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None
    port = read_record(record) if record is not None else ""
    if record is None or not port.isdigit():
        return None
    run_dir = Path(read_record(record.with_suffix(".run")) or Path(tempfile.gettempdir()) / f"agnes-verify-{port}")
    if not (is_own_directory(run_dir) and (run_dir / "owner").is_file() and launched_from(run_dir, root)):
        return None
    sandbox = Sandbox(int(port), run_dir, None, branch_slug(branch_of(root)), branch_created_at(root))
    return sandbox if instance_is_up(sandbox) else None


def target_env(sandbox: Sandbox) -> str:
    if sandbox.port is None or sandbox.run_dir is None:
        return ""
    return f"AGNES_VERIFY_PORT={sandbox.port} AGNES_VERIFY_RUN_DIR={shlex.quote(str(sandbox.run_dir))}"


def targeted(sandbox: Sandbox, command: str) -> str:
    return " ".join(part for part in (target_env(sandbox), command) if part)


def setup_line(sandbox: Sandbox, setup: str) -> str:
    env = target_env(sandbox)
    return f"\n  setup first: {setup}" + (f"\n  on the same instance: {env}" if env else "")


def sandbox_of(root: Path) -> Sandbox:
    launched = launched_sandbox(root)
    if launched is not None:
        return launched
    try:
        result = subprocess.run(
            [str(root / SCRIPTS / "port.sh")], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.SubprocessError) as error:
        return Sandbox(None, None, f"{SCRIPTS}/port.sh could not run: {error}")
    text = result.stdout.strip()
    if result.returncode != 0 or not text.isdigit():
        output = (result.stderr or result.stdout).strip().splitlines()
        return Sandbox(None, None, f"{SCRIPTS}/port.sh exited {result.returncode}: {output[-1] if output else ''}")
    explicit = os.environ.get("AGNES_VERIFY_RUN_DIR")
    run_dir = Path(explicit) if explicit else Path(tempfile.gettempdir()) / f"agnes-verify-{text}"
    owned = run_dir if is_own_directory(run_dir) and launched_from(run_dir, root) else None
    return Sandbox(int(text), owned, None, branch_slug(branch_of(root)), branch_created_at(root))


def branch_slug(branch: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-.") or "detached"


def branch_created_at(root: Path) -> float:
    entries = (
        _git(root, "reflog", "show", "--date=unix", "--format=%gd", f"refs/heads/{branch_of(root)}", "--") or ""
    ).split()
    if not entries:
        moves = (_git(root, "reflog", "show", "--date=unix", "--format=%gd %gs", "HEAD", "--") or "").splitlines()
        entries = [line.split(" ", 1)[0] for line in moves if line.split(" ", 1)[-1].startswith("checkout:")][:1]
    found = re.search(r"@\{(\d+)\}$", entries[-1]) if entries else None
    if found:
        return float(found.group(1))
    git_dir = (_git(root, "rev-parse", "--absolute-git-dir") or "").strip()
    try:
        return Path(git_dir).stat().st_ctime if git_dir else time.time()
    except OSError:
        return time.time()


def launched_from(run_dir: Path, root: Path) -> bool:
    try:
        owner = (run_dir / "owner").read_text(encoding="utf-8").strip()
    except OSError:
        return not (run_dir / "uvicorn.pid").exists()
    return bool(owner) and os.path.realpath(owner) == os.path.realpath(root)


def is_own_directory(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()


def instance_is_up(sandbox: Sandbox) -> bool:
    if sandbox.port is None or sandbox.run_dir is None:
        return False
    try:
        pid = int((sandbox.run_dir / "uvicorn.pid").read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", sandbox.port), timeout=1):
            return True
    except OSError:
        return False


def capture_slug(path: str) -> str:
    parts = urlsplit(path)
    raw = (
        (parts.path.strip("/").replace("/", "__") or "home")
        + (f"_{parts.query}" if parts.query else "")
        + (f"_{parts.fragment}" if parts.fragment else "")
    )
    return re.sub(r"[^a-z0-9_-]+", "-", raw.lower()).strip("-")[:80] or "home"


def newest_capture(sandbox: Sandbox, label: str) -> float | None:
    if sandbox.run_dir is None:
        return None
    folder = sandbox.run_dir / "evidence" / "look" / label
    try:
        times = [shot.stat().st_mtime for shot in folder.glob("*.png") if not shot.name.endswith(FAILED_CAPTURE_SUFFIX)]
    except OSError:
        return None
    fresh = [t for t in times if t >= sandbox.since]
    return max(fresh) if fresh else None


def state_captured_at(sandbox: Sandbox, state: State) -> float | None:
    if sandbox.run_dir is None:
        return None
    report = sandbox.run_dir / "evidence" / "look" / state.label / f"{capture_slug(state.path)}.report.txt"
    try:
        return report.stat().st_mtime
    except OSError:
        return None


def evidence(sandbox: Sandbox, mode: str, name: str) -> Path | None:
    return sandbox.run_dir / "evidence" / mode / sandbox.branch / name if sandbox.run_dir is not None else None


def merge_base(root: Path) -> str | None:
    for candidate in BASE_CANDIDATES:
        out = _git(root, "merge-base", "HEAD", candidate)
        if out and out.strip():
            return out.strip()
    return None


def recorded_base(root: Path) -> str | None:
    branch = branch_of(root)
    recorded = (_git(root, "config", "--get", f"branch.{branch}.{BASE_CONFIG_KEY}") or "").strip()
    if not recorded or _git(root, "merge-base", "--is-ancestor", recorded, "HEAD") is None:
        return None
    created = (_git(root, "reflog", "show", "--format=%H", f"refs/heads/{branch}") or "").split()
    if not created:
        return None
    if recorded == created[-1]:
        return recorded
    parent = (_git(root, "rev-parse", f"{recorded}^") or "").strip()
    subject = (_git(root, "log", "-1", "--format=%s", recorded) or "").strip()
    return recorded if parent == created[-1] and subject.startswith(SAVED_WORK_SUBJECT) else None


def base_of(root: Path) -> str:
    return recorded_base(root) or merge_base(root) or "HEAD"


def changed_paths(root: Path) -> list[str]:
    tracked = _git_required(root, "diff", "--name-only", base_of(root))
    untracked = _git_required(root, "ls-files", "--others", "--exclude-standard")
    return sorted({line.strip() for line in (tracked + "\n" + untracked).splitlines() if line.strip()})


def flow_paths(root: Path, paths: list[str], editing: bool = False) -> list[str]:
    if mode_of(root) != IMPLEMENTATION:
        skips: dict[str, Skip] = {}
    else:
        skips = skipped(root) if editing else valid_skips(root)
    return [p for p in paths if is_ui_path(p) and p not in skips]


def stale_skips(root: Path, changed: list[str]) -> list[str]:
    if mode_of(root) != IMPLEMENTATION:
        return []
    valid = valid_skips(root)
    return [path for path in skipped(root) if path not in valid and path in changed]


def added_lines(root: Path, ui: list[str]) -> list[str]:
    if not ui:
        return []
    diff = _git_required(root, "diff", "-U0", base_of(root), "--", *ui)
    lines = [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    for rel in ui:
        if _git(root, "ls-files", "--error-unmatch", rel) is None:
            try:
                lines += (root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
    return lines


def adds_interactive_control(root: Path, ui: list[str]) -> bool:
    return any(INTERACTIVE.search(line) for line in added_lines(root, ui))


def change_time(root: Path, rel: str) -> float | None:
    path = root / rel
    while True:
        try:
            return path.stat().st_mtime
        except OSError:
            if path == root or path.parent == path:
                return None
            path = path.parent


def newest_change(root: Path, paths: list[str]) -> float | None:
    times = [t for t in (change_time(root, rel) for rel in paths) if t is not None]
    return max(times) if times else None


def listed(paths: list[str]) -> str:
    shown = ", ".join(paths[:LISTED_PATHS])
    return shown + (f" and {len(paths) - LISTED_PATHS} more" if len(paths) > LISTED_PATHS else "")


def read_text(path: Path | None) -> tuple[str, float] | None:
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8"), path.stat().st_mtime
    except OSError:
        return None


def field(text: str, name: str) -> str | None:
    match = re.search(rf"^{re.escape(name)}[ \t]*(.*)$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


def decided(text: str) -> bool:
    decision = field(text, "Decision:")
    return decision is not None and not NO_DECISION.search(decision)


def field_block(text: str, name: str) -> list[str]:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(name):
            block = [line[len(name) :].strip()]
            for following in lines[index + 1 :]:
                if (
                    any(following.startswith(other) for other in NOTE_FIELDS)
                    or not following.strip()
                    or following.startswith("State ")
                ):
                    break
                block.append(following.strip())
            return block
    return []


def open_defects(text: str) -> list[str]:
    block = field_block(text, "Known defects:")
    if not block or (len(block) == 1 and NO_DEFECTS.match(block[0])):
        return []
    items = [item.strip(" -*") for line in block for item in line.split(";")]
    return [item for item in items if item and not ACCEPTED.search(item)]


def finding_ids(review: str) -> list[str]:
    return list(dict.fromkeys(FINDING_ID.findall(review)))


def open_findings(review: str, full: str | None) -> list[str]:
    if full is None or review == full:
        return finding_ids(review)
    fixed = {found for found, verdict in VERIFIED.findall(review) if verdict}
    left = [found for found in finding_ids(full) if found not in fixed]
    return list(dict.fromkeys([*left, *finding_ids(review)]))


def unlisted_findings(review: str, note: str, full: str | None = None) -> list[str]:
    listed_text = "\n".join(field_block(note, "Known defects:") + field_block(note, "Existing defects:"))
    return [found for found in open_findings(review, full) if not re.search(rf"\b{found}\b", listed_text)]


def is_none(value: str | None) -> bool:
    return value is not None and bool(NONE_VALUE.match(value))


def protected_reason(mode: str, paths: list[str]) -> str:
    if mode == PROTOTYPE:
        return (
            f"{listed(paths)}: a prototype does not change the rules, the gates or the design tokens it is built "
            f"from. Of the shared UI it may only fix a review finding in the source of an existing pattern under "
            f"{PATTERNS_PREFIX} (not its catalogue, guards, baselines, fixtures or stories; no new or removed file), "
            f"named as a proposal in the handoff note ({SKILL})."
        )
    return (
        f"{listed(paths)}: this branch changes UI, and UI work does not change the rules, gates, agents or skills "
        "it is checked by. Shared patterns may change when the change needs them. When the task really is about "
        f'these files, the person says so and you record it: `python3 {SCRIPT} tooling "<the person\'s words>"` '
        f"({SKILL})."
    )


def sandbox_problem(sandbox: Sandbox) -> str:
    return f" ({sandbox.problem})" if sandbox.problem else ""


def fit_text(sandbox: Sandbox, mode: str) -> str | None:
    found = read_text(evidence(sandbox, mode, "fit.md"))
    return found[0] if found else None


def fit_todo(sandbox: Sandbox, mode: str) -> Todo | None:
    path = evidence(sandbox, mode, "fit.md")
    where = f"`{path}`" if path else f"`<run dir>/evidence/{mode}/<branch>/fit.md`"
    text = fit_text(sandbox, mode)
    if text is None or any(field(text, name) is None for name in FIT_FIELDS):
        return Todo(
            "fit-missing",
            f"write the fit check {where}: `Checked:` the UX principles (docs/ux-principles/), decisions "
            "(.claude/rules/frontend-decisions.md) and catalogue entries (web/src/patterns/README.md) the request "
            "touches; `Conflict: none`, or the principle or decision it conflicts with and why",
        )
    conflict = field(text, "Conflict:")
    if not is_none(conflict) and not decided(text):
        return Todo(
            "fit-pending",
            f"the fit check {where} names a conflict: stop, tell the person no and why, offer an alternative, and "
            "wait for their choice; then record it as `Decision: <their choice>` and continue",
        )
    return None


def entry_todos(root: Path, mode: str) -> list[Todo]:
    sandbox = sandbox_of(root)
    todos = []
    if not instance_is_up(sandbox):
        todos.append(
            Todo(
                "instance",
                f"start local Agnes: `{SCRIPTS}/start.sh` (it returns on `launch: READY` and leaves it running; "
                f"then `{SCRIPTS}/doctor.sh`){sandbox_problem(sandbox)}",
            )
        )
    if newest_capture(sandbox, BEFORE_LABEL) is None:
        todos.append(
            Todo(
                "before",
                "capture the screen as it is today: "
                f"`{targeted(sandbox, f'{SCRIPTS}/look.sh --label {BEFORE_LABEL}')} <path of the screen>` and read "
                "what it already does",
            )
        )
    fit = fit_todo(sandbox, mode)
    if fit is not None:
        todos.append(fit)
    return todos


def entry_missing(root: Path) -> list[str]:
    return [todo.code for todo in entry_todos(root, mode_of(root))]


def pre_edit_todo(root: Path, edited: list[str]) -> Todo | None:
    mode = mode_of(root)
    ui = flow_paths(root, edited, editing=True)
    guarded = [p for p in edited if p.startswith(PROTECTED_PREFIXES)]
    ui_work = bool(guarded) and (bool(ui) or bool(flow_paths(root, changed_paths(root))))
    protected = protected_in(root, mode, guarded, ui_work)
    if protected:
        return Todo("protected", protected_reason(mode, protected))
    if not ui:
        return None
    missing = entry_todos(root, mode)
    if not missing:
        return None
    return Todo(
        "entry",
        f"Every UI change ({mode} mode) is built in the running app, from what the screen does today and a fit "
        "check. Before the first UI edit: "
        + "; then ".join(todo.text for todo in missing)
        + f". Then retry this edit. A step that fails: stop and report it with its output ({SKILL}).",
    )


def pre_edit_reason(root: Path, edited: list[str]) -> str | None:
    todo = pre_edit_todo(root, edited)
    return todo.text if todo is not None else None


def parse_states(text: str) -> tuple[list[State], list[str]]:
    states: list[State] = []
    problems: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        command, _sep, setup = line.partition(SETUP_SEPARATOR)
        match = STATE_LINE.match(command)
        if match is None or not STATE_ID.fullmatch(match.group(1)):
            problems.append(f"line {number}: not `<id>: <path> [look steps]` with a lower-case id")
            continue
        try:
            args = tuple(shlex.split(match.group(2)))
        except ValueError as error:
            problems.append(f"line {number}: {error}")
            continue
        values = {i + 1 for i, arg in enumerate(args) if arg in LOOK_VALUE_FLAGS}
        paths = [arg for i, arg in enumerate(args) if i not in values and arg.startswith("/")]
        if "--label" in args or any(arg.startswith("--label=") for arg in args):
            problems.append(f"line {number}: leave out --label, the gate names the capture after the id")
        elif len(paths) != 1:
            problems.append(f"line {number}: needs exactly one app path such as /artifacts, found {len(paths)}")
        elif any(state.id == match.group(1) for state in states):
            problems.append(f"line {number}: the id {match.group(1)} is used twice")
        else:
            states.append(State(match.group(1), paths[0], args, setup.strip()))
    return states, problems


def states_todos(root: Path, sandbox: Sandbox, mode: str, ui: list[str], changed_at: float) -> list[Todo]:
    path = evidence(sandbox, mode, "states.md")
    where = f"`{path}`" if path else f"`<run dir>/evidence/{mode}/<branch>/states.md`"
    found = read_text(path)
    if found is None:
        return [
            Todo(
                "states-missing",
                f"write the state inventory {where}: one line `<id>: <path> [--click/--fill/--press/--wait steps]` "
                "per state the change adds or touches (each control behind a click, long content, empty, loading, "
                "error, narrow width, the data that makes it appear)",
            )
        ]
    states, problems = parse_states(found[0])
    todos = [Todo("states-invalid", f"fix the state inventory {where}: {problem}") for problem in problems]
    if not states:
        return [*todos, Todo("states-empty", f"the state inventory {where} lists no state")]
    if not any(state.has_step for state in states) and adds_interactive_control(root, ui):
        todos.append(
            Todo(
                "states-interactive",
                f"the change adds an interactive control, so the state inventory {where} needs the state behind it: "
                "an entry with the `--click` (or `--press`, `--fill`) that opens it",
            )
        )
    for state in states:
        captured = state_captured_at(sandbox, state)
        if captured is None or captured < changed_at:
            todos.append(
                Todo(
                    "state-capture",
                    f"capture the state `{state.id}` after the last UI change: `{targeted(sandbox, state.command)}`, "
                    "then read its "
                    "screenshots and layout findings and fix what you can",
                )
            )
    return todos


def note_todos(sandbox: Sandbox, mode: str, changed_at: float, changed: list[str]) -> tuple[list[Todo], bool]:
    path = evidence(sandbox, mode, NOTES[mode])
    where = f"`{path}`" if path else f"`<run dir>/evidence/{mode}/<branch>/{NOTES[mode]}`"
    found = read_text(path)
    if found is None:
        return (
            [
                Todo(
                    "note-missing",
                    f"write the note {where} with the lines {', '.join(NOTE_FIELDS)} (Open: is the link straight to "
                    "the changed screen in the running instance)",
                )
            ],
            False,
        )
    text, written_at = found
    screenshots_enough = mode == PROTOTYPE and bool(SCREENSHOTS_ENOUGH.search(text))
    todos = [
        Todo("note-field", f"add the line `{name}` to the note {where}") for name in NOTE_FIELDS if name not in text
    ]
    link = OPEN_LINK.search(text)
    if not screenshots_enough and (link is None or link.group(1) != str(sandbox.port)):
        todos.append(
            Todo(
                "note-link",
                f"put the link to the changed screen (http://127.0.0.1:{sandbox.port}/…) after `Open:` in {where}",
            )
        )
    if written_at < changed_at:
        todos.append(Todo("note-stale", f"update the note {where}: UI files changed after it was written"))
    if mode == IMPLEMENTATION and "Simulated:" in text and not is_none(field(text, "Simulated:")):
        todos.append(
            Todo(
                "simulated",
                "implementation mode ships real behaviour: replace what the note lists under `Simulated:` with the "
                "real thing (or move this work to a prototype with /prototype), then write `Simulated: nothing`",
            )
        )
    if mode == PROTOTYPE and is_none(field(text, "Proposals:")):
        fit = fit_text(sandbox, mode) or ""
        if not is_none(field(fit, "Conflict:")) and decided(fit):
            todos.append(
                Todo(
                    "fit-proposal",
                    f"the person accepted a conflict in the fit check: name it under `Proposals:` in {where}",
                )
            )
    proposal = pattern_proposal_todo(mode, changed, text, where)
    return todos + ([proposal] if proposal else []), screenshots_enough


def proposal_name(pattern_file: str) -> str:
    name = Path(pattern_file).name
    return name if name[:1].islower() and name.endswith(".css") else name.split(".")[0]


ENTRY_SUBJECT = re.compile(r"[`*\s]*(?P<name>[\w./-]+)[`*]*\s*(?:\((?P<files>[^)]*)\))?")
ENTRY_MARKER = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")


def proposal_entries(note: str) -> list[str]:
    lines = (ENTRY_MARKER.sub("", line) for line in field_block(note, "Proposals:"))
    return [entry.strip() for line in lines for entry in line.split(";")]


def entry_names(entry: str, pattern_file: str) -> bool:
    subject = ENTRY_SUBJECT.match(entry)
    if subject is None:
        return False
    aliases = {proposal_name(pattern_file), Path(pattern_file).name, pattern_file}
    listed = re.split(r"[\s,`*]+", subject.group("files") or "")
    return not aliases.isdisjoint((subject.group("name").rstrip("."), *listed))


def pattern_proposal_todo(mode: str, changed: list[str], note: str, where: str) -> Todo | None:
    if mode != PROTOTYPE:
        return None
    entries = proposal_entries(note)
    unnamed = sorted(
        {
            proposal_name(p)
            for p in changed
            if p.startswith(PATTERNS_PREFIX) and not any(entry_names(entry, p) for entry in entries)
        }
    )
    if not unnamed:
        return None
    return Todo(
        "pattern-proposal",
        f"this prototype changes shared patterns the note does not name ({', '.join(unnamed)}): name each under "
        f"`Proposals:` in {where}, one entry per pattern that starts with its name, then the pages that use it and "
        "that they look and behave as before; a pattern changed in a stylesheet several patterns share is written "
        "with that file in parentheses right after its name, as in `Note (patterns.css): Chat, Handover`",
    )


def change_stamp(root: Path) -> str | None:
    changed = changed_paths(root)
    ui = set(flow_paths(root, changed))
    watched = [p for p in changed if p in ui or p.startswith(PROTECTED_PREFIXES)]
    if not watched:
        return None
    newest = newest_change(root, watched)
    found = read_text(evidence(sandbox_of(root), mode_of(root), "states.md"))
    return f"{len(watched)}:{newest if newest is not None else 0:.3f}:{inventory_hash(found[0] if found else '')}"


def inventory_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def reviewer_stamp(root: Path) -> str | None:
    stamp = change_stamp(root)
    sandbox = sandbox_of(root)
    mode = mode_of(root)
    found = read_text(evidence(sandbox, mode, "states.md"))
    snapshot = evidence(sandbox, mode, f"{INVENTORY_PREFIX}{inventory_hash(found[0] if found else '')}.md")
    if stamp is not None and snapshot is not None:
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(found[0] if found else "")
    return stamp


def counted_reviews(root: Path) -> tuple[int, str]:
    found = read_text(evidence(sandbox_of(root), mode_of(root), ROUNDS))
    count, _, seen = found[0].strip().partition(" ") if found else ("", "", "")
    return (int(count) if count.isdigit() else 0), seen


def review_rounds(root: Path) -> int:
    return counted_reviews(root)[0]


def write_review_rounds(root: Path, rounds: int, seen: str) -> None:
    path = evidence(sandbox_of(root), mode_of(root), ROUNDS)
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{rounds} {seen}")


def rounds_are_reset_by_hooks(root: Path) -> bool:
    path = evidence(sandbox_of(root), mode_of(root), ROUNDS)
    return path is not None and path.is_file()


def expect_review_rounds(root: Path) -> None:
    if not rounds_are_reset_by_hooks(root):
        write_review_rounds(root, 0, "")


def review_version(root: Path) -> str:
    path = evidence(sandbox_of(root), mode_of(root), "review.md")
    try:
        return str(path.stat().st_mtime_ns) if path is not None else ""
    except OSError:
        return ""


def full_review_path(root: Path) -> Path | None:
    mode = mode_of(root)
    return evidence(sandbox_of(root), mode, FULL_REVIEW) if mode == PROTOTYPE else None


def full_review_of(sandbox: Sandbox, mode: str) -> str | None:
    found = read_text(evidence(sandbox, mode, FULL_REVIEW)) if mode == PROTOTYPE else None
    return found[0] if found else None


def count_review_round(root: Path) -> None:
    rounds, seen = counted_reviews(root)
    version = review_version(root)
    if version and version != seen:
        write_review_rounds(root, rounds + 1, version)
        keep = full_review_path(root)
        review = evidence(sandbox_of(root), mode_of(root), "review.md")
        if rounds == 0 and keep is not None and review is not None:
            keep.write_bytes(review.read_bytes())


def reset_review_rounds(root: Path) -> None:
    write_review_rounds(root, 0, review_version(root))
    keep = full_review_path(root)
    if keep is not None:
        keep.unlink(missing_ok=True)


def is_fix_check(text: str, full: str | None) -> bool:
    return full is not None and text != full


def written_by_reviewer(text: str, full: str | None) -> bool:
    return REVIEW_SIGNATURE.match(text) is not None and (is_fix_check(text, full) or len(text) >= REVIEW_MIN_CHARS)


def review_content_problem(text: str, full: str | None) -> str | None:
    if is_fix_check(text, full):
        verdicts = {found for found, _fixed in VERIFIED.findall(text)}
        missing = [found for found in finding_ids(full or "") if found not in verdicts]
        if missing:
            return (
                f"its check of the fixes gives no verdict for {', '.join(missing)}: one line "
                "`Verified F<n>: fixed` or `Verified F<n>: still there, <what it sees>` per finding of the first review"
            )
        closing = FINDINGS_LINE.search(text)
        if closing is None:
            return "its check of the fixes has no `Findings:` line (`Findings: none`, or the ids of new findings)"
        declared = set(DECLARED_ID.findall(closing.group(1)))
        described = set(finding_ids(text))
        if declared != described:
            unmatched = ", ".join(sorted(declared ^ described, key=lambda found: int(found[1:])))
            return (
                f"its `Findings:` line and its finding entries disagree on {unmatched}: "
                "each new finding has its own entry starting with its id, and the line lists exactly those ids"
            )
        return None
    if not finding_ids(text) and not NO_FINDINGS.search(text):
        return "its findings carry no ids: each starts with `F1`, `F2`, …, or it says `Findings: none`"
    return None


def signed_review(root: Path) -> bool:
    sandbox = sandbox_of(root)
    mode = mode_of(root)
    found = read_text(evidence(sandbox, mode, "review.md"))
    return found is not None and written_by_reviewer(found[0], full_review_of(sandbox, mode))


def rounds_limit(mode: str) -> str:
    if mode == PROTOTYPE:
        return "twice for this request (the full review and the check of its fixes), which is the limit"
    return f"{MAX_REVIEW_ROUNDS[mode]} times for this request, which is the limit"


def review_round_refusal(root: Path) -> str | None:
    mode = mode_of(root)
    if review_rounds(root) < MAX_REVIEW_ROUNDS[mode] or not signed_review(root):
        return None
    return (
        f"The reviewer has run {rounds_limit(mode)}. Do not review or fix further: name every finding that is left "
        "by its id under `Known defects:` in the note and give the person the result; a state added since gets its "
        f"own capture and a `State <id>:` line in the note instead of a review. Their next message starts a new "
        f"count ({SKILL})."
    )


def walked(state_id: str, text: str | None) -> bool:
    return text is not None and f"State {state_id}:" in text


def review_scope(sandbox: Sandbox, mode: str, review: str | None) -> set[str] | None:
    signed = REVIEW_SIGNATURE.match(review or "")
    if signed is None:
        return None
    seen = signed.group(1).rsplit(":", 1)[-1]
    snapshot = read_text(evidence(sandbox, mode, f"{INVENTORY_PREFIX}{seen}.md"))
    current = read_text(evidence(sandbox, mode, "states.md"))
    if snapshot is None and current is not None and inventory_hash(current[0]) == seen:
        snapshot = current
    if snapshot is None:
        return None
    states, _problems = parse_states(snapshot[0])
    return {state.label for state in states}


def covered(state: State, review: str | None, scope: set[str] | None) -> bool:
    return scope is not None and state.label in scope and walked(state.id, review)


def current_states(sandbox: Sandbox, mode: str) -> list[State]:
    found = read_text(evidence(sandbox, mode, "states.md"))
    return parse_states(found[0])[0] if found else []


def review_todo(root: Path, sandbox: Sandbox, mode: str, stamp: str | None) -> Todo | None:
    how = (
        f"run the `{REVIEWER}` agent as a subagent with only the person's request and the path of the screen "
        "(not what you built) and wait for it; it walks every state in the inventory and saves its own reply to "
    )
    after = ". Fix what you can and run it again; never write that file yourself"
    path = evidence(sandbox, mode, "review.md")
    where = f"`{path}`" if path else f"`<run dir>/evidence/{mode}/<branch>/review.md`"
    found = read_text(path)
    if found is None:
        return Todo("review", how + where + after)
    text = found[0]
    full = full_review_of(sandbox, mode)
    signed = REVIEW_SIGNATURE.match(text)
    if signed is None or not written_by_reviewer(text, full):
        return Todo("review", how + f"{where} (the file there is not a review written by the reviewer)" + after)
    if rounds_are_reset_by_hooks(root):
        count_review_round(root)
    full = full_review_of(sandbox, mode)
    verification = is_fix_check(text, full)
    capped = review_rounds(root) >= MAX_REVIEW_ROUNDS[mode]
    if full is not None and not verification:
        how = (
            f"run the `{REVIEWER}` agent as a subagent to check the fixes, with only the person's request, the path "
            f"of the screen and the line `{VERIFY_LINE} {evidence(sandbox, mode, FULL_REVIEW)}`, and wait for it; it "
            "re-walks only the states the first review's findings named and the states added or changed since, says "
            "of each finding whether it is fixed, adds no new cosmetic finding and saves its own reply to "
        )
        after = (
            ". This is the last review for this request: what it finds still open goes under `Known defects:`; "
            "never write that file yourself"
        )
    if capped:
        how = (
            f"the reviewer has run {rounds_limit(mode)}, and its last review is incomplete: do not run it again, tell "
            "the person what the review left out and that their next message allows a new one; the review is at "
        )
        after = ""
    if signed.group(1) != stamp and not capped:
        code = "review-verify" if full is not None and not verification else "review-stale"
        return Todo(code, how + f"{where} (files changed after the last review)" + after)
    scope = review_scope(sandbox, mode, text)
    full_scope = review_scope(sandbox, mode, full) if verification else None
    due = [state for state in current_states(sandbox, mode) if not (verification and covered(state, full, full_scope))]
    unwalked = [state for state in due if not covered(state, text, scope)]
    if unwalked and not capped:
        names = ", ".join(state.id for state in unwalked)
        return Todo("review-states", how + f"{where} (it did not walk the states {names})" + after)
    missed = [state.id for state in unwalked if scope is None or state.label in scope]
    if missed:
        return Todo(
            "review-missed-states",
            f"the last review the request allows ({where}) did not walk the states {', '.join(missed)}, which were in "
            "the inventory it was given. It cannot run again and you may not check them in its place: tell the "
            "person these states were not reviewed, so the flow ends not complete; their next message allows a new "
            "review",
        )
    problem = review_content_problem(text, full)
    if problem is not None:
        return Todo("review-incomplete" if verification else "review-unnumbered", how + f"{where} ({problem})" + after)
    return None


def late_state_todos(root: Path, sandbox: Sandbox, mode: str) -> list[Todo]:
    if review_rounds(root) < MAX_REVIEW_ROUNDS[mode]:
        return []
    review = read_text(evidence(sandbox, mode, "review.md"))
    if review is None:
        return []
    note_path = evidence(sandbox, mode, NOTES[mode])
    note = read_text(note_path)
    full = full_review_of(sandbox, mode)
    scope = review_scope(sandbox, mode, review[0])
    full_scope = review_scope(sandbox, mode, full) if is_fix_check(review[0], full) else None
    if scope is None:
        return []
    return [
        Todo(
            "late-state",
            f"the state `{state.id}` was added or changed after the last review the request allows, so it gets no "
            f"review: capture it (`{state.command}`), read its screenshots and layout findings, fix what you can, and "
            f"write the line `State {state.id}: <what you saw>` in the note `{note_path}`",
        )
        for state in current_states(sandbox, mode)
        if state.label not in scope
        and not covered(state, full, full_scope)
        and not walked(state.id, note[0] if note else None)
    ]


def findings_todo(sandbox: Sandbox, mode: str) -> Todo | None:
    review = read_text(evidence(sandbox, mode, "review.md"))
    note_path = evidence(sandbox, mode, NOTES[mode])
    note = read_text(note_path)
    if review is None or note is None:
        return None
    unlisted = unlisted_findings(review[0], note[0], full_review_of(sandbox, mode))
    if not unlisted:
        return None
    return Todo(
        "findings-unlisted",
        f"the review has findings the note `{note_path}` does not name ({', '.join(unlisted)}): fix each one and run "
        "the reviewer again while the request allows it, or name each by its id under `Known defects:` (under "
        "`Existing defects:` when it was there before the change)",
    )


def stop_todos(root: Path) -> list[Todo]:
    mode = mode_of(root)
    changed = changed_paths(root)
    ui = flow_paths(root, changed)
    protected = protected_in(root, mode, changed, bool(ui))
    if protected:
        return [
            Todo(
                "protected",
                f"This {mode} branch changes files it must leave alone: "
                + protected_reason(mode, protected)
                + " Restore them from the base branch before finishing.",
            )
        ]
    changed_at = newest_change(root, ui)
    if not ui or changed_at is None:
        rolled_back = mode == PROTOTYPE and published_stamp(root) is not None and artifact_state(root) == "stale"
        shared = artifact_todo(root) if rolled_back else None
        return [shared] if shared is not None else []
    sandbox = sandbox_of(root)
    todos: list[Todo] = []
    fit = fit_todo(sandbox, mode)
    if fit is not None:
        todos.append(fit)
    todos += states_todos(root, sandbox, mode, ui, changed_at)
    notes, screenshots_enough = note_todos(sandbox, mode, changed_at, changed)
    todos += notes
    unreviewed = review_todo(root, sandbox, mode, change_stamp(root))
    if unreviewed is not None:
        todos.append(unreviewed)
    else:
        unlisted = findings_todo(sandbox, mode)
        if unlisted is not None:
            todos.append(unlisted)
    todos += late_state_todos(root, sandbox, mode)
    if mode == PROTOTYPE:
        shared = artifact_todo(root)
        if shared is not None and (shared.code != "artifact-ask" or not todos):
            todos.append(shared)
    if mode == PROTOTYPE and not screenshots_enough and not instance_is_up(sandbox):
        todos.append(
            Todo(
                "instance",
                f"leave local Agnes running for the person: `{SCRIPTS}/start.sh` (or write `Screenshots are "
                f"enough: yes` in the note when they said so){sandbox_problem(sandbox)}",
            )
        )
    return todos


def artifact_approved(root: Path) -> bool:
    try:
        store = json.loads((root / ARTIFACT_STORE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(store, dict) and any(
        isinstance(entry, dict) and entry.get("artifact_id") for entry in store.values()
    )


def artifact_answer(root: Path) -> str | None:
    answers = [value for value in branch_values(root, ARTIFACT_CONFIG_KEY) if value in ARTIFACT_ANSWERS]
    return answers[-1] if answers else None


def published_stamp(root: Path) -> str | None:
    stamps = branch_values(root, PUBLISHED_CONFIG_KEY)
    return stamps[-1] if stamps else None


def publish_stamp(root: Path) -> str:
    note = read_text(evidence(sandbox_of(root), PROTOTYPE, NOTES[PROTOTYPE]))
    handoff = hashlib.sha256(note[0].encode() if note else b"").hexdigest()[:8]
    return f"{change_stamp(root) or 'unchanged'}:{handoff}"


def artifact_state(root: Path) -> str:
    if artifact_approved(root):
        return "published" if published_stamp(root) == publish_stamp(root) else "stale"
    return artifact_answer(root) or "unasked"


def artifact_todo(root: Path) -> Todo | None:
    state = artifact_state(root)
    if state == "stale":
        return Todo(
            "artifact-publish",
            "the person approved sharing this prototype as an artifact and it changed since it was last published: "
            "`python3 scripts/dev/prototype_artifact.py publish --profile dev`, then commit `prototype/artifact.json`",
        )
    if state != "unasked":
        return None
    return Todo(
        "artifact-ask",
        f"end your message with this question, once: “{ARTIFACT_QUESTION}” Then record that you asked: "
        f"`python3 {SCRIPT} artifact asked`. On yes, publish (`python3 scripts/dev/prototype_artifact.py publish "
        f"--profile dev`); on no, record it (`python3 {SCRIPT} artifact declined`) and publish nothing",
    )


def ready_todos(root: Path) -> list[Todo]:
    if mode_of(root) != IMPLEMENTATION:
        return []
    todos = stop_todos(root)
    if not flow_paths(root, changed_paths(root)):
        return todos
    sandbox = sandbox_of(root)
    fit = fit_text(sandbox, IMPLEMENTATION) or ""
    conflict = field(fit, "Conflict:")
    if conflict is not None and not is_none(conflict) and not OWNER_CHANGED.match(field(fit, "Decision:") or ""):
        todos.append(
            Todo(
                "fit-conflict",
                f"the change conflicts with a principle or decision ({conflict}). It is not ready until the decision's "
                "owner changed that decision (`Decision: owner changed it: <link>` in the fit check) or the solution "
                "changed so that `Conflict: none` holds",
            )
        )
    note = read_text(evidence(sandbox, IMPLEMENTATION, NOTES[IMPLEMENTATION]))
    defects = open_defects(note[0]) if note else []
    if defects:
        todos.append(
            Todo(
                "defects-open",
                f"known defects of this change not yet accepted ({'; '.join(defects)}): fix each one, or have a person "
                "accept it and write `accepted by <name>` in that defect's own item (one item per `;` or per `- ` line "
                "under `Known defects:`), or write `Known defects: none`",
            )
        )
    return todos


def stop_reason(root: Path, last_hold: bool = False) -> str | None:
    todos = stop_todos(root)
    if not todos:
        return None
    mode = mode_of(root)
    if todos[0].code == "protected":
        return todos[0].text
    lead = (
        "A prototype is finished when the person can open it."
        if mode == PROTOTYPE
        else "A UI change is finished when it was seen working in the running app, state by state."
    )
    closing = (
        f"\nThis is the last hold. If a step cannot be met, stop and start your last message with `{NOT_COMPLETE}`, "
        "then list each unmet step above with the exact output of what failed and the fix of the cause you propose. "
        "Never skip a step, never call screenshots enough on your own, never edit the gate."
        if last_hold
        else f"\nIf a step fails, stop and report it with its output; do not work around it. The flow is in {SKILL}."
    )
    stale = [
        f"\n{path} changed after it was left out as non-visual, so it is back in the flow; when the change is "
        f"still not visual, confirm that with `python3 {SCRIPT} skip --again {path}` (it takes several paths) "
        "instead of the steps above."
        for path in stale_skips(root, changed_paths(root))
    ]
    return (
        f"{lead} Still to do ({mode} mode) before you finish:\n"
        + "\n".join(f"- [{item.code}] {item.text}" for item in todos)
        + "".join(stale)
        + "\nThen give the person the result in your last message: the link, what to try, what is simulated and "
        "the few defects that matter most, in plain words. Ids, pixel values and the full list stay in the "
        "note; name the note by its file name, not its full path."
        + (
            "\nThe person may already have read a message from you this turn. Do not repeat it: after these steps "
            "say only what changed since, in a sentence or two."
            if mode == PROTOTYPE
            else ""
        )
        + closing
    )


def unmet_summary(root: Path) -> str:
    try:
        todos = stop_todos(root)
    except GateError as error:
        return f"{NOT_COMPLETE} the gate could not check this branch: {error}"
    codes = ", ".join(dict.fromkeys(todo.code for todo in todos))
    return f"{NOT_COMPLETE} the turn ended with unmet steps ({codes}). Run `python3 {SCRIPT} status` for the list."


def states_listing(root: Path) -> str:
    mode = mode_of(root)
    sandbox = sandbox_of(root)
    path = evidence(sandbox, mode, "states.md")
    found = read_text(path)
    if found is None:
        return f"no state inventory at {path or f'<run dir>/evidence/{mode}/<branch>/states.md'}"
    states, problems = parse_states(found[0])
    lines = [
        f"{state.id}: {targeted(sandbox, state.command)}" + (setup_line(sandbox, state.setup) if state.setup else "")
        for state in states
    ]
    return "\n".join([*lines, *(f"problem: {p}" for p in problems)])


def verify_scope(root: Path) -> str:
    mode = mode_of(root)
    sandbox = sandbox_of(root)
    full = full_review_of(sandbox, mode)
    if full is None:
        return "no first review to verify: this is a full review of every state"
    scope = review_scope(sandbox, mode, full)
    added = [
        f"{state.id}: {state.command}" for state in current_states(sandbox, mode) if not covered(state, full, scope)
    ]
    return "\n".join(
        [
            f"first review: {evidence(sandbox, mode, FULL_REVIEW)}",
            f"findings to verify: {', '.join(finding_ids(full)) or 'none'}",
            f"new findings start at F{len(finding_ids(full)) + 1}",
            "states added or changed since the first review, or not walked by it:" + ("" if added else " none"),
            *(f"  {line}" for line in added),
        ]
    )


def status(root: Path) -> str:
    mode = mode_of(root)
    sandbox = sandbox_of(root)
    lines = [
        f"ui flow: {mode} mode on branch {branch_of(root) or 'unknown'}",
        f"review rounds: {review_rounds(root)} of {MAX_REVIEW_ROUNDS[mode]}",
        f"instance: {'up' if instance_is_up(sandbox) else 'not running'} (port {sandbox.port}, {sandbox.run_dir})"
        + sandbox_problem(sandbox),
        f"before capture: {'yes' if newest_capture(sandbox, BEFORE_LABEL) else 'no'}",
    ]
    valid = valid_skips(root)
    lines += [
        f"skipped (explicit, non-visual): {skip.path}: {skip.reason}"
        + ("" if skip.path in valid else " [stale: the file changed after the skip, so it is back in the flow]")
        for skip in skipped(root).values()
    ]
    tooling = tooling_reason(root)
    if tooling is not None:
        lines.append(f"rules, gates, agents and skills may change: {tooling}")
    if mode == PROTOTYPE:
        lines.append(f"artifact: {ARTIFACT_STATES[artifact_state(root)]}")
    try:
        todos = ready_todos(root) if mode == IMPLEMENTATION else stop_todos(root)
    except GateError as error:
        return "\n".join([*lines, f"{NOT_COMPLETE} the gate could not check this branch: {error}"])
    if not todos:
        return "\n".join([*lines, "every step is met"])
    return "\n".join([*lines, f"{NOT_COMPLETE} unmet steps:", *(f"- [{t.code}] {t.text}" for t in todos)])


def record(root: Path, key: str, value: str) -> None:
    branch = branch_of(root)
    if not branch or branch == "HEAD":
        raise GateError("not on a branch")
    _git_required(root, "config", "--add", f"branch.{branch}.{key}", value)


def skip_paths(args: list[str]) -> list[str]:
    if args[0] != "--from":
        return args
    if len(args) != 2:
        raise GateError("skip --from takes one file that lists a path per line, then the reason")
    try:
        listed = Path(args[1]).read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise GateError(f"cannot read {args[1]}: {error}") from error
    return [line.strip() for line in listed if line.strip()]


def skip_requests(root: Path, args: list[str]) -> list[Skip]:
    if args[0] == "--again":
        known = skipped(root)
        stale = stale_skips(root, changed_paths(root))
        named = list(dict.fromkeys(args[1:]))
        fresh = [path for path in named if path not in stale]
        if not named or fresh:
            raise GateError(
                "skip --again takes the skipped files that changed and are still not visual; "
                f"changed since their skip: {', '.join(stale) or 'none'}"
            )
        return [Skip(path, content_digest(root, path), known[path].reason) for path in named]
    reason = args[-1].strip()
    if len(args) < 2 or not reason or args[:-1] == ["--from"]:
        raise GateError('skip takes the paths, then the reason: skip <path>... "<why it is not visual>"')
    if len(reason.split()) == 1 and (is_ui_path(reason) or (root / reason).is_file()):
        raise GateError(f"the last argument is the reason the change is not visual, and {reason} is a path")
    paths = skip_paths(args[:-1])
    outside = [path for path in paths if not is_ui_path(path)]
    if not paths or outside:
        raise GateError(
            f"not UI files of this repository, so the flow does not cover them: {', '.join(outside) or 'none given'}"
        )
    return [Skip(path, content_digest(root, path), reason) for path in dict.fromkeys(paths)]


def main(argv: list[str]) -> int:
    commands = ("status", "stamp", "review-path", "states", "verify-scope")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
    if top.returncode != 0:
        sys.stderr.write("ui_flow: FAILED not in a git checkout\n")
        return 2
    root = Path(top.stdout.strip())
    try:
        if argv[1:2] == ["skip"] and len(argv) > 2:
            if mode_of(root) == PROTOTYPE:
                sys.stderr.write("ui_flow: FAILED a prototype is all visual; nothing in it is skipped\n")
                return 1
            for skip in skip_requests(root, argv[2:]):
                record(root, SKIP_CONFIG_KEY, f"{skip.path}\t{skip.digest}\t{skip.reason}")
                print(f"ui flow: {skip.path} is outside the flow on this branch ({skip.reason}); say so in the PR body")
            return 0
        if argv[1:2] == ["tooling"] and len(argv) == 3 and argv[2].strip():
            if mode_of(root) == PROTOTYPE:
                sys.stderr.write("ui_flow: FAILED a prototype never changes rules, gates, agents or skills\n")
                return 1
            record(root, TOOLING_CONFIG_KEY, argv[2].strip())
            print("ui flow: rules, gates, agents and skills may change on this branch; say why in the PR body")
            return 0
        if argv[1:2] == ["artifact"] and len(argv) == 3 and argv[2] in ARTIFACT_ANSWERS:
            if mode_of(root) != PROTOTYPE:
                sys.stderr.write("ui_flow: FAILED only a prototype branch is shared as an artifact\n")
                return 1
            record(root, ARTIFACT_CONFIG_KEY, argv[2])
            print(f"ui flow: artifact {argv[2]} on this branch; {ARTIFACT_STATES[argv[2]]}")
            return 0
        if len(argv) != 2 or argv[1] not in commands:
            sys.stderr.write(
                "usage: ui_flow.py status|stamp|review-path|states|verify-scope\n"
                '       ui_flow.py skip <path>... "<why it is not visual>"\n'
                '       ui_flow.py skip --from <file of paths> "<why it is not visual>"\n'
                "       ui_flow.py skip --again <path>...\n"
                '       ui_flow.py tooling "<the person\'s words>"\n'
                "       ui_flow.py artifact asked|declined\n"
            )
            return 2
        if argv[1] == "stamp":
            print(reviewer_stamp(root) or "none")
        elif argv[1] == "review-path":
            path = evidence(sandbox_of(root), mode_of(root), "review.md")
            if path is None:
                sys.stderr.write("ui_flow: FAILED this checkout has no run directory; start the instance first\n")
                return 1
            print(path)
        elif argv[1] == "states":
            print(states_listing(root))
        elif argv[1] == "verify-scope":
            print(verify_scope(root))
        else:
            print(status(root))
    except GateError as error:
        sys.stderr.write(f"ui_flow: FAILED {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
