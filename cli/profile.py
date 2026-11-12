from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
DEFAULT_PROFILE = "default"
MARKER_RELPATH = Path(".claude") / "agnes" / "profile.json"
MARKER_VERSION = 1
MAX_SERVER_LENGTH = 2048
WORKSPACES_FILE = "workspaces.json"
NAME_RULE = "lowercase letters, digits and hyphens; 1-32 characters, starting with a letter or digit"
PROFILE_BLOCK_BEGIN = "<!-- BEGIN agnes-profile (managed by 'agnes init'; edits inside are overwritten) -->"
PROFILE_BLOCK_END = "<!-- END agnes-profile -->"


class InvalidProfileName(ValueError):
    exit_code = 2

    def __init__(self, name: str, message: str | None = None):
        self.name = name
        self.user_message = message or f"'{name}' is not a valid CLI profile name ({NAME_RULE})"
        self.hint = "See the existing profiles with: agnes profile list"
        super().__init__(self.user_message)


class ProfileNotFound(Exception):
    exit_code = 2

    def __init__(self, name: str, existing: list[str]):
        self.name = name
        self.existing = existing
        self.user_message = f"profile '{name}' does not exist. Existing profiles: {', '.join(existing)}."
        self.hint = f"Create it with: agnes --profile {name} auth login --server <url>"
        super().__init__(self.user_message)


class WorkspaceProfileMismatch(Exception):
    exit_code = 2

    def __init__(
        self,
        *,
        kind: str,
        workspace: Path,
        user_message: str,
        hint: str,
        bound_profile: str | None = None,
        bound_server: str | None = None,
        active_profile: str | None = None,
        active_server: str | None = None,
    ):
        self.kind = kind
        self.workspace = workspace
        self.user_message = user_message
        self.hint = hint
        self.bound_profile = bound_profile
        self.bound_server = bound_server
        self.active_profile = active_profile
        self.active_server = active_server
        super().__init__(user_message)


@dataclass(frozen=True)
class Resolution:
    name: str
    reason: str
    workspace: Path | None


_explicit: str | None = None


def validate_name(name: str) -> str:
    if not isinstance(name, str) or PROFILE_NAME_RE.fullmatch(name) is None:
        raise InvalidProfileName(str(name))
    return name


def config_base() -> Path:
    return Path(os.environ.get("AGNES_CONFIG_DIR") or os.path.expanduser("~/.config/agnes"))


def agnes_home() -> Path:
    return Path.home() / ".agnes"


def _nested(root: Path, name: str) -> Path:
    validate_name(name)
    return root if name == DEFAULT_PROFILE else root / "profiles" / name


def profile_config_dir(name: str, *, create: bool = False) -> Path:
    d = _nested(config_base(), name)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def profile_agnes_dir(name: str, *, create: bool = False) -> Path:
    d = _nested(agnes_home(), name)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def install_state_dir(*, create: bool = True) -> Path:
    d = config_base()
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def bootstrap_token_path(name: str | None = None) -> Path:
    return profile_agnes_dir(name or active_profile()) / "token"


def profile_exists(name: str) -> bool:
    if validate_name(name) == DEFAULT_PROFILE:
        return True
    return profile_config_dir(name).is_dir()


def list_profiles() -> list[str]:
    root = config_base() / "profiles"
    names: list[str] = []
    try:
        entries = list(root.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if entry.name == DEFAULT_PROFILE or PROFILE_NAME_RE.fullmatch(entry.name) is None:
            continue
        if entry.is_dir():
            names.append(entry.name)
    return [DEFAULT_PROFILE, *sorted(names)]


def set_explicit_profile(name: str | None) -> None:
    global _explicit
    _explicit = None if name is None else validate_name(name)


def explicit_profile() -> str | None:
    return _explicit


@contextmanager
def activated(name: str) -> Iterator[None]:
    validate_name(name)
    previous = _explicit
    set_explicit_profile(name)
    try:
        yield
    finally:
        set_explicit_profile(previous)


def strip_profile_argv(argv: list[str]) -> tuple[list[str], str | None]:
    out = list(argv[:1])
    found: str | None = None
    i = 1
    while i < len(argv):
        token = argv[i]
        if token == "--":
            out.extend(argv[i:])
            break
        if token == "--profile" or token.startswith("--profile="):
            if token == "--profile":
                if i + 1 >= len(argv):
                    raise InvalidProfileName("", "--profile needs a profile name")
                value = argv[i + 1]
                i += 2
            else:
                value = token[len("--profile=") :]
                i += 1
            if found is not None:
                raise InvalidProfileName(value, "--profile given twice")
            found = validate_name(value)
            continue
        out.append(token)
        i += 1
    return out, found


def _is_workspace(p: Path) -> bool:
    from cli.lib.workspace_resolve import is_workspace_shaped

    try:
        return is_workspace_shaped(p) or (p / MARKER_RELPATH).is_file()
    except OSError:
        return False


def find_workspace_upwards(start: Path) -> Path | None:
    try:
        current = Path(start).resolve()
    except OSError:
        return None
    for candidate in (current, *current.parents):
        if _is_workspace(candidate):
            return candidate
    return None


def _is_unsafe_char(ch: str) -> bool:
    code = ord(ch)
    return code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F or 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069


def display(value: object) -> str:
    text = str(value)
    out = []
    for ch in text:
        if not _is_unsafe_char(ch):
            out.append(ch)
        elif ord(ch) <= 0xFF:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(f"\\u{ord(ch):04x}")
    return "".join(out)


def is_valid_server(server: object) -> bool:
    from urllib.parse import urlsplit

    if not isinstance(server, str) or not server or len(server) > MAX_SERVER_LENGTH:
        return False
    if any(_is_unsafe_char(ch) or ch.isspace() for ch in server):
        return False
    try:
        parts = urlsplit(server)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def _invalid_marker(workspace: Path, why: str) -> WorkspaceProfileMismatch:
    return WorkspaceProfileMismatch(
        kind="invalid-marker",
        workspace=workspace,
        user_message=(
            f"workspace {display(workspace)} has an unreadable CLI profile marker "
            f"{display(workspace / MARKER_RELPATH)} ({why})"
        ),
        hint=f"re-run agnes --profile <name> init in {display(workspace)}",
    )


def read_marker(workspace: Path) -> dict | None:
    path = Path(workspace) / MARKER_RELPATH
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _invalid_marker(Path(workspace), str(exc)) from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _invalid_marker(Path(workspace), "not JSON") from exc
    if not isinstance(data, dict):
        raise _invalid_marker(Path(workspace), "not an object")
    name = data.get("profile")
    if not isinstance(name, str) or PROFILE_NAME_RE.fullmatch(name) is None:
        raise _invalid_marker(Path(workspace), "invalid profile name")
    server = data.get("server")
    if not is_valid_server(server):
        raise _invalid_marker(Path(workspace), "server is not a plain http(s) URL")
    return data


def atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    import tempfile

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_marker(workspace: Path, name: str, server: str) -> Path:
    validate_name(name)
    path = Path(workspace) / MARKER_RELPATH
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"version": MARKER_VERSION, "profile": name, "server": server}, indent=2) + "\n"
    atomic_write_text(path, body)
    return path


def _realpath(workspace: Path) -> str:
    return os.path.realpath(str(workspace))


def _workspaces_file(name: str) -> Path:
    return profile_config_dir(name) / WORKSPACES_FILE


def bound_workspaces(name: str) -> list[str]:
    try:
        data = json.loads(_workspaces_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = data.get("workspaces") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, str)]


def _write_workspaces(name: str, entries: list[str]) -> None:
    path = profile_config_dir(name, create=True) / WORKSPACES_FILE
    body = json.dumps({"version": 1, "workspaces": entries}, indent=2) + "\n"
    atomic_write_text(path, body)


def workspace_is_recorded(name: str, workspace: Path) -> bool:
    return _realpath(workspace) in bound_workspaces(name)


def record_workspace(name: str, workspace: Path) -> None:
    real = _realpath(workspace)
    for other in list_profiles():
        if other == name:
            continue
        entries = bound_workspaces(other)
        if real in entries:
            _write_workspaces(other, [e for e in entries if e != real])
    entries = bound_workspaces(name)
    if real not in entries:
        _write_workspaces(name, [*entries, real])


def bind_workspace(workspace: Path, name: str, server: str) -> Path:
    record_workspace(name, workspace)
    return write_marker(workspace, name, server)


def _untrusted_marker(workspace: Path, name: str) -> WorkspaceProfileMismatch:
    return WorkspaceProfileMismatch(
        kind="untrusted-marker",
        workspace=workspace,
        bound_profile=name,
        user_message=(
            f"the CLI profile marker in {display(workspace)} names profile '{name}', but it was not created by this "
            "machine's CLI for that profile (the workspace was never set up here, or it has moved)"
        ),
        hint=(
            f"If you trust this directory, bind it: run agnes --profile {name} init --force --server-url "
            f"{profile_server(name) or '<server>'} in {display(workspace)}"
        ),
    )


def _trusted_marker(workspace: Path) -> dict | None:
    marker = read_marker(workspace)
    if marker is not None and not workspace_is_recorded(marker["profile"], workspace):
        raise _untrusted_marker(workspace, marker["profile"])
    return marker


def resolve(cwd: Path | None = None) -> Resolution:
    if os.environ.get("AGNES_SESSION_ID"):
        return Resolution(DEFAULT_PROFILE, "sandbox", None)
    if _explicit is not None:
        return Resolution(_explicit, "flag", None)
    try:
        start = Path.cwd() if cwd is None else Path(cwd)
    except OSError:
        start = None
    workspace = find_workspace_upwards(start) if start is not None else None
    if workspace is not None:
        marker = _trusted_marker(workspace)
        if marker is not None:
            return Resolution(marker["profile"], "workspace", workspace)
        return Resolution(DEFAULT_PROFILE, "workspace-unmarked", workspace)
    if "AGNES_PROFILE" in os.environ:
        value = os.environ["AGNES_PROFILE"]
        if value in ("", DEFAULT_PROFILE):
            return Resolution(DEFAULT_PROFILE, "env", None)
        if PROFILE_NAME_RE.fullmatch(value) is None:
            raise InvalidProfileName(value, f"AGNES_PROFILE='{value}' is not a valid profile name ({NAME_RULE})")
        return Resolution(value, "env", None)
    return Resolution(DEFAULT_PROFILE, "default", None)


def active_profile() -> str:
    return resolve().name


def is_default() -> bool:
    return active_profile() == DEFAULT_PROFILE


def profile_config(name: str) -> dict:
    import yaml

    path = profile_config_dir(name) / "config.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def profile_server(name: str) -> str | None:
    server = profile_config(name).get("server")
    return str(server).rstrip("/") if server else None


def profile_name_from_server(server: str) -> str | None:
    from urllib.parse import urlsplit

    parts = urlsplit(server.strip())
    try:
        port = parts.port
    except ValueError:
        port = None
    host = (parts.hostname or "").lower()
    raw = "-".join(part for part in (host, str(port or ""), parts.path.lower()) if part)
    name = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:32].strip("-")
    return name if PROFILE_NAME_RE.fullmatch(name) else None


def _numbered(base: str, n: int) -> str:
    suffix = f"-{n}"
    return base[: 32 - len(suffix)].rstrip("-") + suffix


@dataclass(frozen=True)
class ProfileSuggestion:
    name: str
    exists: bool


def suggest_profile_for(server: str) -> ProfileSuggestion | None:
    from cli.config import _same_server

    names = list_profiles()
    for name in names:
        current = profile_server(name)
        if current and _same_server(current, server):
            return ProfileSuggestion(name, exists=True)
    base = profile_name_from_server(server)
    if base is None:
        return None
    candidate, n = base, 2
    while candidate in names:
        candidate, n = _numbered(base, n), n + 1
    return ProfileSuggestion(candidate, exists=False)


def _host(server: str | None) -> str:
    from urllib.parse import urlsplit

    return urlsplit(server or "").netloc


def scope_prefix() -> str:
    name = active_profile()
    if name == DEFAULT_PROFILE:
        return ""
    from cli.config import resolve_server_url

    host = _host(resolve_server_url())
    return f"{name} ({host}): " if host else f"{name}: "


def _label(name: str, server: str | None) -> str:
    return f"'{display(name)}' ({display(server)})" if server else f"'{display(name)}'"


def check_workspace_binding(workspace: Path) -> None:
    from cli.config import _same_server, resolve_server_url

    if os.environ.get("AGNES_SESSION_ID"):
        return
    workspace = Path(workspace)
    marker = _trusted_marker(workspace)
    bound = marker["profile"] if marker else DEFAULT_PROFILE
    active = active_profile()
    if bound != active:
        bound_server = marker["server"] if marker else profile_server(DEFAULT_PROFILE)
        active_server = resolve_server_url()
        raise WorkspaceProfileMismatch(
            kind="profile",
            workspace=workspace,
            bound_profile=bound,
            bound_server=bound_server,
            active_profile=active,
            active_server=active_server,
            user_message=(
                f"workspace {display(workspace)} is bound to CLI profile {_label(bound, bound_server)}, "
                f"but this command runs as profile {_label(active, active_server)}"
            ),
            hint=(
                f"Run it as the workspace's profile: agnes --profile {bound} <command>; "
                f"or re-bind the workspace: agnes --profile {active} init"
            ),
        )
    if marker is None:
        return
    if not profile_exists(bound):
        raise WorkspaceProfileMismatch(
            kind="missing-profile",
            workspace=workspace,
            bound_profile=bound,
            bound_server=marker["server"],
            active_profile=active,
            user_message=(
                f"workspace {display(workspace)} is bound to CLI profile '{bound}', which does not exist on this machine"
            ),
            hint=f"Recreate it and re-bind: agnes --profile {bound} init (in {display(workspace)})",
        )
    active_server = resolve_server_url()
    if active_server is None or not _same_server(str(marker["server"]), active_server):
        raise WorkspaceProfileMismatch(
            kind="server",
            workspace=workspace,
            bound_profile=bound,
            bound_server=marker["server"],
            active_profile=active,
            active_server=active_server,
            user_message=(
                f"workspace {display(workspace)} was set up for {display(marker['server'])}, but CLI profile "
                f"'{active}' points at {display(active_server or 'no server')}"
            ),
            hint=(
                f"Sign in: agnes --profile {active} auth login --server {display(marker['server'])}; "
                f"or re-run agnes --profile {active} init here"
            ),
        )


def workspace_claude_md_block(name: str, server: str) -> str:
    return (
        f"This workspace is bound to the Agnes CLI profile `{name}` ({server}). "
        "A plain `agnes …` command run here reaches that instance. To reach another instance, "
        "pass its profile explicitly: `agnes --profile <name> …`; `agnes profile list` shows them."
    )


def strip_workspace_claude_md_block(text: str) -> str:
    from cli.lib.user_scope import _split_on_block

    try:
        parts = _split_on_block(text, PROFILE_BLOCK_BEGIN, PROFILE_BLOCK_END)
    except ValueError:
        return text
    if parts is None:
        return text
    before, _inside, after = parts
    return before + after.removeprefix("\n")


def sync_workspace_claude_md_block(workspace: Path, name: str, server: str | None) -> str:
    from cli.lib.user_scope import remove_rails_block, upsert_rails_block

    claude_md = Path(workspace) / "CLAUDE.md"
    if name == DEFAULT_PROFILE:
        try:
            present = PROFILE_BLOCK_BEGIN in claude_md.read_text(encoding="utf-8")
        except OSError:
            present = False
        if not present:
            return "absent"
        return remove_rails_block(claude_md, PROFILE_BLOCK_BEGIN, PROFILE_BLOCK_END)
    content = workspace_claude_md_block(name, server or profile_server(name) or "server unknown")
    return upsert_rails_block(claude_md, content, PROFILE_BLOCK_BEGIN, PROFILE_BLOCK_END)
