"""CLI configuration — token storage, server URL, sync state."""

import json
import os
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import quote


# In-process override for `get_token()`. Used by `agnes init --token X` and
# `agnes auth import-token` to force a specific token for the duration of a
# scoped block, EVEN WHEN `~/.config/agnes/token.json` already holds a
# different (possibly stale) token. Without this override, `get_token()`
# reads the on-disk token first and the explicit `--token` argument is
# silently ignored — the bug Devin Review caught at cli/commands/init.py:99.
#
# A ContextVar is used (not a plain global) so concurrent callers — async
# tasks, threads — each see their own override, and a leaked override in
# one task can't corrupt another. `_token_override.set(...)` returns a
# token used to reset; the `_with_token_override` context manager scopes it.
_token_override: ContextVar[Optional[str]] = ContextVar(
    "agnes_cli_token_override",
    default=None,
)


@contextmanager
def _with_token_override(token: Optional[str]) -> Iterator[None]:
    """Set `_token_override` for the duration of the block.

    `get_token()` checks the override BEFORE reading `token.json`, so any
    in-block call returns the supplied token regardless of on-disk state.
    Restores the prior override (if any) on exit so nested overrides nest
    correctly.
    """
    if not token:
        yield
        return
    reset_token = _token_override.set(token)
    try:
        yield
    finally:
        _token_override.reset(reset_token)


def _config_dir() -> Path:
    from cli.profile import active_profile, profile_config_dir

    return profile_config_dir(active_profile(), create=True)


DEFAULT_SERVER_URL = "http://localhost:8000"


def get_server_url() -> str:
    config = load_config()
    return os.environ.get("AGNES_SERVER", config.get("server", DEFAULT_SERVER_URL))


def conversation_link(url: object, session_id: object) -> str | None:
    if not isinstance(url, str) or not url.startswith("/"):
        url = f"/chat?session={quote(str(session_id), safe='')}" if session_id else None
    if url is None:
        return None
    return get_server_url().rstrip("/") + url


def resolve_server_url(explicit: Optional[str] = None) -> Optional[str]:
    """Explicit flag → ``AGNES_SERVER`` → saved config. ``None`` when unknown.

    The counterpart to `get_server_url()` for commands that must not INVENT a
    server. `get_server_url()` falls back to ``http://localhost:8000``, which
    is right for a local dev loop and wrong for anything that then acts on it:
    `agnes auth login` used to open a browser at that default, so a user who
    forgot ``--server`` saw only "localhost refused to connect" with nothing
    naming the real cause. Commands that need a REAL server resolve here and
    refuse on ``None``.

    Trailing slashes are stripped so a pasted ``https://host/`` and a typed
    ``https://host`` persist identically.
    """
    if explicit:
        return explicit.rstrip("/")
    env = os.environ.get("AGNES_SERVER")
    if env:
        return env.rstrip("/")
    saved = (load_config() or {}).get("server")
    if saved:
        return str(saved).rstrip("/")
    return None


def get_token() -> Optional[str]:
    # In-process override wins over BOTH the on-disk file and the env var.
    # Set by `_with_token_override(...)`; used by `agnes init --token X`
    # to force the explicit arg through the verify call even when a stale
    # `~/.config/agnes/token.json` exists.
    if (override := _token_override.get()) is not None:
        return override
    # Chat-sandbox context: AGNES_SESSION_ID is set only by the chat
    # runner's spawn env, alongside a FRESHLY-minted short-lived session
    # JWT in AGNES_TOKEN (ChatManager._spawn_runner re-mints on every
    # spawn/respawn). Any token.json found here — e.g. written by an
    # in-session `agnes init`, or replayed workspace state — is by
    # definition staler than the env credential and must not shadow it,
    # or a respawned runner 401s with the previous spawn's expired token.
    # Empty/unset env (e.g. the AGNES_SESSION_JWT_SEED fallback minted
    # "") still falls through to the file rather than returning a blank
    # credential. Analyst laptops (no AGNES_SESSION_ID) keep the
    # historical file-over-env order — token.json written by `agnes
    # init` stays canonical there.
    if os.environ.get("AGNES_SESSION_ID"):
        if env_token := os.environ.get("AGNES_TOKEN"):
            return env_token
    token_file = _config_dir() / "token.json"
    if token_file.exists():
        data = json.loads(token_file.read_text(encoding="utf-8"))
        if _saved_token_belongs_elsewhere(data):
            return os.environ.get("AGNES_TOKEN") or None
        return active_elevation_token(data) or data.get("access_token")
    return os.environ.get("AGNES_TOKEN")


ELEVATION_KEY = "elevated"
_ELEVATION_MARGIN = timedelta(seconds=30)


def _elevation_expiry(record: object) -> Optional[datetime]:
    if not isinstance(record, dict):
        return None
    try:
        expiry = datetime.fromisoformat(str(record.get("expires_at") or ""))
    except ValueError:
        return None
    return expiry if expiry.tzinfo else expiry.replace(tzinfo=UTC)


def active_elevation_token(data: dict) -> Optional[str]:
    record = data.get(ELEVATION_KEY)
    expiry = _elevation_expiry(record)
    if expiry is None or not isinstance(record, dict) or not record.get("token"):
        return None
    if expiry - _ELEVATION_MARGIN <= datetime.now(UTC):
        return None
    return str(record["token"])


def saved_tokens(data: Optional[dict]) -> set[str]:
    if not data:
        return set()
    tokens = {data.get("access_token")}
    record = data.get(ELEVATION_KEY)
    if isinstance(record, dict):
        tokens.add(record.get("token"))
    return {t for t in tokens if t}


def base_token(token: Optional[str] = None) -> Optional[str]:
    token = token if token is not None else get_token()
    data = _read_token_file()
    if data and token and token == active_elevation_token(data):
        return data.get("access_token") or token
    return token


def elevation_token() -> Optional[str]:
    data = _read_token_file()
    record = (data or {}).get(ELEVATION_KEY)
    return str(record["token"]) if isinstance(record, dict) and record.get("token") else None


def signed_in_token() -> Optional[str]:
    data = _read_token_file()
    if not data or _saved_token_belongs_elsewhere(data):
        return None
    return data.get("access_token") or None


def save_elevation(token: str, expires_at: str, token_id: Optional[str], for_sign_in: Optional[str] = None) -> bool:
    data = _read_token_file()
    if not data or not data.get("access_token"):
        return False
    if for_sign_in is not None and data.get("access_token") != for_sign_in:
        return False
    data[ELEVATION_KEY] = {"token": token, "expires_at": expires_at, "token_id": token_id}
    _write_token_file(data)
    return True


def clear_elevation() -> Optional[dict]:
    data = _read_token_file()
    if not data or ELEVATION_KEY not in data:
        return None
    record = data.pop(ELEVATION_KEY)
    _write_token_file(data)
    return record if isinstance(record, dict) else None


def is_active_elevation(token: Optional[str]) -> bool:
    data = _read_token_file()
    return bool(token and data and token == active_elevation_token(data))


def drop_revoked_elevation(token: Optional[str]) -> bool:
    if not token or _token_override.get() is not None:
        return False
    data = _read_token_file()
    if not data or token != active_elevation_token(data):
        return False
    data.pop(ELEVATION_KEY, None)
    _write_token_file(data)
    return True


def _revoke_replaced_elevation(previous: Optional[dict]) -> None:
    record = (previous or {}).get(ELEVATION_KEY)
    if not isinstance(record, dict) or not record.get("token"):
        return
    from cli.client import revoke_token

    revoke_token(str(record["token"]), server=_token_server(previous or {}))


def elevation_status() -> Optional[dict]:
    data = _read_token_file()
    if not data or _saved_token_belongs_elsewhere(data):
        return None
    record = data.get(ELEVATION_KEY)
    expiry = _elevation_expiry(record)
    if expiry is None:
        return None
    return {"expires_at": expiry.isoformat(), "active": active_elevation_token(data) is not None}


# One warning per process: `get_token()` runs on every request.
_warned_server_mismatch = False


def _normalize_server(url: str) -> tuple[str, str, Optional[int], str]:
    """Compare servers the way HTTP does: case-insensitive scheme/host, default ports."""
    from urllib.parse import urlsplit

    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None:
        port = {"https": 443, "http": 80}.get(scheme)
    return scheme, (parts.hostname or "").lower(), port, parts.path.rstrip("/")


def _same_server(a: str, b: str) -> bool:
    return _normalize_server(a) == _normalize_server(b)


def _token_server(data: dict) -> Optional[str]:
    """The server a saved token was issued for.

    Recorded in ``token.json`` itself since sign-ins started stamping it; a
    file written before that falls back to ``config.yaml``'s ``server``, which
    `save_config` pins into the file before it lets that key change.
    """
    server = data.get("server") or (load_config() or {}).get("server")
    return str(server) if server else None


def _saved_token_belongs_elsewhere(data: dict) -> bool:
    """True when the CLI is pointed at a server other than the one ``data``'s token was issued for.

    ``token.json`` wins over ``AGNES_TOKEN`` on a laptop, while the server comes
    from ``AGNES_SERVER`` first — so pointing ``AGNES_SERVER`` at a second
    instance used to send the first instance's credential to the second
    instance's host. The same happened after re-pointing ``config.yaml``
    (`agnes config set-server`). With no recorded server on either side there is
    nothing to compare and the legacy behavior stands. The chat sandbox is out
    of scope: its runner rewrites ``AGNES_SERVER`` to the local relay, which
    never matches a saved server, yet still reaches the same instance.
    """
    global _warned_server_mismatch
    if os.environ.get("AGNES_SESSION_ID"):
        return False
    target = os.environ.get("AGNES_SERVER") or (load_config() or {}).get("server")
    token_server = _token_server(data)
    if not target or not token_server or _same_server(str(target), token_server):
        return False
    if not os.environ.get("AGNES_TOKEN") and not _warned_server_mismatch:
        _warned_server_mismatch = True
        import sys

        print(
            f"agnes: not using the saved sign-in — it belongs to {token_server.rstrip('/')}, "
            f"but the CLI is pointed at {str(target).rstrip('/')} (AGNES_SERVER or config.yaml). "
            "Sign in to that server, set AGNES_TOKEN for it, "
            "or use a CLI profile per instance (agnes profile list).",
            file=sys.stderr,
        )
    return True


def saved_token_for(server_url: str) -> Optional[str]:
    """The saved token, only when it was issued for ``server_url`` (or its server is unknown).

    For callers that read the saved credential to use against an explicit
    server rather than through `get_token()` (`agnes init --server-url`).
    """
    data = _read_token_file()
    if not data:
        return None
    token_server = _token_server(data)
    if token_server and not _same_server(token_server, server_url):
        return None
    return data.get("access_token") or None


def _read_token_file() -> Optional[dict]:
    try:
        data = json.loads((_config_dir() / "token.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _saved_server() -> str | None:
    import yaml

    try:
        return (load_config() or {}).get("server")
    except yaml.YAMLError:
        return None


def save_token(token: str, email: str, role: Optional[str] = None, server: Optional[str] = None):
    """Persist token + email + the server it was issued for to ~/.config/agnes/token.json.

    ``server`` defaults to the server this process is pointed at
    (`resolve_server_url`) — every sign-in path exports or saves it before the
    token lands. It is what `get_token()` checks before sending the token
    anywhere, and ``config.yaml``'s ``server`` is moved to it so the next
    command targets the instance just signed in to.

    The ``role`` parameter is accepted for back-compat with older callers
    but is no longer written — authorization derives from group memberships
    server-side, not from a CLI-cached label. Old token.json files with a
    ``role`` field are still readable; the field is simply ignored.

    The file holds a plaintext bearer token, so it is written with mode
    ``0o600`` (owner read/write only) rather than left at the ambient umask
    (commonly ``0o644`` — world-readable). The chmod happens on a temp file
    in the same dir *before* the atomic rename, so a reader never observes a
    world-readable transient state. ``os.fchmod`` is best-effort and
    Windows-safe: on filesystems / platforms that don't honor it the token
    still lands and native ACLs apply (mirrors
    ``cli/lib/initial_workspace.py``).
    """
    server = (server or resolve_server_url() or "").rstrip("/") or None
    record = {"access_token": token, "email": email}
    if server:
        record["server"] = server
        _saved_server()
    previous = _read_token_file()
    _write_token_file(record)
    _revoke_replaced_elevation(previous)
    if server:
        saved = _saved_server()
        if not saved or not _same_server(str(saved), server):
            save_config({"server": server})


def _write_token_file(record: dict) -> None:
    body = json.dumps(record, indent=2)
    config_dir = _config_dir()
    token_file = config_dir / "token.json"
    fd, tmp_str = tempfile.mkstemp(prefix=".token.", dir=str(config_dir))
    tmp_path = Path(tmp_str)
    try:
        try:
            os.write(fd, body.encode("utf-8"))
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, NotImplementedError, OSError):
                # Windows / filesystem that doesn't honor fchmod — native
                # ACLs apply, token contents still land.
                pass
        finally:
            os.close(fd)
        os.replace(tmp_path, token_file)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def clear_token():
    token_file = _config_dir() / "token.json"
    if token_file.exists():
        token_file.unlink()


def load_config() -> dict:
    config_file = _config_dir() / "config.yaml"
    if config_file.exists():
        import yaml

        loaded = yaml.safe_load(config_file.read_text(encoding="utf-8"))
        # A non-mapping config.yaml (hand-edited to a scalar/list) must not
        # propagate a list/str to callers that do `config.get(...)`.
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _workspace_sync_state_file(workspace: Path) -> Path:
    """`<workspace>/.claude/agnes/sync_state.json` — the Agnes-owned,
    per-workspace scratch dir also used for the connector-params `.env`
    (`cli/lib/initial_workspace.py`) and the `agnes update` run log
    (`cli/commands/update.py`); workspace templates that ship a
    `.gitignore` already exclude `.claude/agnes/`.

    Deliberately NOT `<workspace>/.claude/sync_state.json` — that path is
    step 8's own state file (`cli/lib/pull_sync.py::_read_sync_state` /
    `_write_sync_state`, keyed by `direct_tables` / `data_packages` /
    `memory_domains`), a different schema owned by a different module.
    """
    return Path(workspace) / ".claude" / "agnes" / "sync_state.json"


def _get_workspace_sync_state(workspace: Path) -> dict:
    """Read-only: the workspace's own state if it exists, else a one-time
    migration seed from the legacy machine-global file (never persisted
    here — see `get_sync_state`'s docstring for why)."""
    state_file = _workspace_sync_state_file(workspace)
    if state_file.exists():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    legacy_file = _config_dir() / "sync_state.json"
    if legacy_file.exists():
        try:
            legacy_state = json.loads(legacy_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            legacy_state = None
        if isinstance(legacy_state, dict):
            return legacy_state
    return {}


def get_sync_state(workspace: Optional[Path] = None) -> dict:
    """Read the sync-state blob `run_pull` uses for its download-gate hash
    comparison (and whatever else a caller stashes alongside ``tables``).

    ``workspace=None`` (the default) preserves the historical machine-global
    behavior — ``~/.config/agnes/sync_state.json`` (or ``$AGNES_CONFIG_DIR``)
    — unchanged, so every caller that predates workspace scoping (e.g.
    `agnes diagnose system --local`) keeps working exactly as before.

    Passing ``workspace`` reads the WORKSPACE-scoped file instead
    (`_workspace_sync_state_file`) — issue #1311: the machine-global file let
    a second workspace on the same machine inherit the first workspace's
    fresh download hashes and wrongly conclude its own stale parquet was
    already up to date (the existence guard in `cli/lib/pull.py`'s download
    gate catches an ABSENT file, not a stale one keyed by a hash that
    matches only because another workspace wrote it).

    One-time migration, and read-only: if the workspace has no scoped state
    yet but the legacy machine-global file does, this returns a seed built
    from it so the first pull after upgrading doesn't re-download every
    table — but does NOT write the seed to disk itself. That keeps a bare
    read (e.g. under `run_pull(dry_run=True)`, which reads sync state before
    its own dry-run short-circuit) side-effect-free; the seed becomes
    durable only once a caller round-trips it through `save_sync_state(...,
    workspace)`, exactly like `run_pull`'s normal read-then-save flow. The
    legacy file itself is never modified or deleted, so an older CLI
    version — or a second, not-yet-migrated workspace — can still read it.
    """
    if workspace is not None:
        return _get_workspace_sync_state(Path(workspace))
    state_file = _config_dir() / "sync_state.json"
    if state_file.exists():
        return json.loads(state_file.read_text(encoding="utf-8"))
    return {}


def save_sync_state(state: dict, workspace: Optional[Path] = None):
    """Persist the sync-state blob. ``workspace=None`` writes the legacy
    machine-global file (unchanged default, see `get_sync_state`); passing
    ``workspace`` writes `_workspace_sync_state_file` instead, creating
    `<workspace>/.claude/agnes/` on demand."""
    if workspace is not None:
        state_file = _workspace_sync_state_file(Path(workspace))
        state_file.parent.mkdir(parents=True, exist_ok=True)
    else:
        state_file = _config_dir() / "sync_state.json"
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _pin_legacy_token_server(new_server: str) -> None:
    """Record the current server in a pre-stamp ``token.json`` before ``config.yaml`` moves.

    Such a file's provenance is ``config.yaml``'s ``server``; re-pointing that
    key would otherwise make the old token look issued for the new server.
    """
    data = _read_token_file()
    if not data or data.get("server"):
        return
    current = (load_config() or {}).get("server")
    if current and not (new_server and _same_server(str(current), new_server)):
        _write_token_file({**data, "server": str(current).rstrip("/")})


def save_config(data: dict):
    """Persist server URL and other config to config.yaml.

    Merges into any existing mapping so a re-run never clobbers unrelated keys
    (e.g. ``workspace_root``). If the existing file is unparseable YAML or a
    non-mapping (corrupted, or hand-edited to a scalar/list) it cannot be
    merged — back it up to a ``.corrupt`` sibling and write a fresh mapping
    rather than crash. ``agnes config set-server`` is the install-time repair
    path, so it must recover a broken config, not raise on it.
    """
    import yaml

    if "server" in data:
        _pin_legacy_token_server(str(data["server"] or ""))
    config_file = _config_dir() / "config.yaml"
    existing: dict = {}
    if config_file.exists():
        raw = config_file.read_text(encoding="utf-8")
        try:
            loaded = yaml.safe_load(raw)
        except yaml.YAMLError:
            loaded = None
        if isinstance(loaded, dict):
            existing = loaded
        elif raw.strip():
            # Non-empty but unparseable / non-mapping — preserve it for
            # forensics before overwriting with a clean mapping.
            backup = config_file.with_name(f"config.yaml.corrupt.{os.getpid()}")
            try:
                backup.write_text(raw, encoding="utf-8")
            except OSError:
                pass
    existing.update(data)
    body = yaml.dump(existing, default_flow_style=False)
    config_dir = _config_dir()
    fd, tmp_str = tempfile.mkstemp(prefix=".config.", dir=str(config_dir))
    tmp_path = Path(tmp_str)
    try:
        try:
            os.write(fd, body.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp_path, config_file)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def get_workspace_root() -> Optional[str]:
    """Absolute path of the analyst workspace anchored at `agnes init`.

    This is the single source of truth for where Claude Code session
    transcripts live: `agnes push` encodes it to the projects-dir folder
    name and scans that folder. Written by `agnes init` and back-filled by
    `agnes self-upgrade` for clients installed before the config key existed.
    Returns ``None`` when unset (push then uploads nothing).
    """
    config = load_config()
    val = config.get("workspace_root")
    return val or None


def set_workspace_root(path: str) -> None:
    """Persist the workspace root to config.yaml (merges, doesn't clobber)."""
    save_config({"workspace_root": str(path)})
