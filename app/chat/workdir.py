"""Per-user workspace and per-session working-directory lifecycle."""

from __future__ import annotations

import json
import logging
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from app.chat.profiles import ChatProfile

from app.chat.persistence import ChatRepository
from app.chat.types import validate_chat_session_id
from app.instance_config import get_instance_brand_short
from src.initial_workspace import (
    TemplateStatus,
    brand_template_text,
    copy_branded_file,
    initialize_default_workspace,
    initialize_workspace_from_template,
    read_sentinel_server_url,
)
from src.memory_rules import AGENT_NOTES_FILENAME

from app.chat.views_rails import sync_workspace_views_rails

logger = logging.getLogger(__name__)


class MarketplaceSnapshotStale(ValueError):
    pass


class MarketplaceIdentityUnavailable(ValueError):
    def __init__(self, cause: str) -> None:
        super().__init__(f"session marketplace identity unavailable: {cause}")
        self.cause = cause


def _without_plugins_marker(data_dir: Path, chat_id: str) -> Path:
    validate_chat_session_id(chat_id)
    return data_dir / "native_runtime" / f"{chat_id}.without-plugins"


def continue_without_plugins(data_dir: Path, chat_id: str) -> None:
    validate_chat_session_id(chat_id)
    root = data_dir / "native_runtime"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.close(
            os.open(f"{chat_id}.without-plugins", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        )
    finally:
        os.close(parent_fd)


def runs_without_plugins(data_dir: Path, chat_id: str) -> bool:
    marker = _without_plugins_marker(data_dir, chat_id)
    return marker.is_file() and not marker.is_symlink()


#: Where ``POST /api/chat/uploads`` writes, relative to the user's workspace.
#: Named here rather than in the endpoint because this module is what makes
#: the directory REACHABLE: it is linked into every session dir below, and
#: ``app/api/chat_uploads.py`` imports the name so the writer and the linker
#: can never drift onto two different directories.
UPLOADS_DIRNAME = "uploads"

UPLOADS_OBJECTS_DIRNAME = ".objects"
UPLOAD_STORAGE_FLAT = "flat"
UPLOAD_STORAGE_BY_ID = "by_id"

#: ``uploads`` is what the user hands IN — a pasted screenshot, a CSV from the
#: "+" menu. Without the link the endpoint's own hint ("available in your next
#: chat sandbox session") was not true of any path the agent could name: the
#: workspace is mounted at its absolute host path, which nothing in the
#: conversation knows. Linked, the file is at ``uploads/<name>`` relative to
#: the working directory, and because the link points at the live workspace
#: directory a file pasted MID-session is there too, not only one that
#: predates the spawn.
#:
#: The docker provider's profile-session mounts are derived from this SAME
#: list (``app/chat/docker_provider.py``) — the allowlist of what a profiled
#: sandbox may see must never be inferred from the agent-writable session dir.
WORKSPACE_LINK_ENTRIES = (
    ".claude",
    "CLAUDE.md",
    "snapshots",
    "scripts",
    "scaffolds",
    UPLOADS_DIRNAME,
    "CLAUDE.local.md",
)


_CHANNEL_WITHHELD_ENTRIES = frozenset({"snapshots", "scripts", "scaffolds", "CLAUDE.local.md"})


#: Bundled skills that only make sense when a feature is switched on, keyed by
#: the flag that governs them. The workspace tree ships every skill it has, and
#: nothing consults the instance's own configuration — so on an instance with
#: data apps OFF the agent still learns the data-app workflow and reaches for
#: it. Observed on a live instance: asked for a chart, it loaded
#: `agnes-data-apps-extras`, called `data_apps_list`, and got a 404
#: `data_apps_disabled` — a wasted round trip, and worse, the skill had already
#: aimed it at building a hosted dashboard for what was a one-off plot.
# skill name -> (config section, key, env var, DEFAULT when unset).
_FEATURE_GATED_SKILLS = {
    "agnes-data-apps-extras": ("data_apps", "enabled", "AGNES_DATA_APPS_ENABLED", False),
    "artifact-collaboration": ("artifacts", "enabled", "AGNES_ARTIFACTS_ENABLED", False),
    "artifact-live-data": ("artifacts", "enabled", "AGNES_ARTIFACTS_ENABLED", False),
    "artifact-content-systems": ("artifacts", "enabled", "AGNES_ARTIFACTS_ENABLED", False),
    "artifact-outreach": ("artifacts", "enabled", "AGNES_ARTIFACTS_ENABLED", False),
    "artifact-publisher": ("artifacts", "enabled", "AGNES_ARTIFACTS_ENABLED", False),
    "agent-wallet": ("wallet", "enabled", "", False),
    "workflow-designer": ("features", "agent_workflows", "", False),
    "dataapp-development": ("data_apps", "enabled", "AGNES_DATA_APPS_ENABLED", False),
}


def skill_disabled_on_this_instance(skill_name: str) -> bool:
    """Is this bundled skill gated off by an instance feature flag?

    The single reader of ``_FEATURE_GATED_SKILLS``, shared by the sandbox
    prune below and by ``app.chat.skills_catalog`` — the composer's slash menu
    lists the SHIPPED template, not the converged workspace, so without a
    common gate it went on advertising a skill whose files the prune had
    already removed.
    """
    from app.instance_config import feature_enabled

    gate = _FEATURE_GATED_SKILLS.get(skill_name)
    if gate is None:
        return False
    section, key, env_var, default = gate
    return not feature_enabled(section, key, env_var=env_var, default=default)


def _reconcile_feature_gated_skills(ws: Path, bundled_template_dir: Path, *, allow_restore: bool = True) -> None:
    """Make the workspace's gated skills agree with the instance's flags.

    Both directions, because pruning alone is a one-way door: a skill removed
    while its feature was off was never put back when the operator turned the
    feature on again, so the assistant lost it permanently on every workspace
    that had already converged (the template copy that would restore it only
    runs on a reinit, and a feature flag is not something ``needs_reinit``
    compares). Restoring is the same shape as the prune — copy the directory
    back from the bundled tree, which is the source this only ever subtracted
    from. (#2869)
    """
    import shutil

    _prune_disabled_feature_skills(ws)

    # PRUNING applies everywhere — a skill for a feature this instance does not
    # have is useless whoever shipped it. RESTORING does not: in template-
    # OVERRIDE mode the operator's repo is authoritative for the workspace
    # tree, and copying a skill in from the SHIPPED default because a flag is
    # on would add something their template deliberately omits. Restore only
    # puts back what the default tree would have provided anyway.
    # (#2869)
    if not allow_restore:
        return

    skills_root = ws / ".claude" / "skills"
    src_root = bundled_template_dir / ".claude" / "skills"
    if not src_root.is_dir():
        return
    for skill_name in _FEATURE_GATED_SKILLS:
        if skill_disabled_on_this_instance(skill_name):
            continue
        src = src_root / skill_name
        target = skills_root / skill_name
        if not src.is_dir() or target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, target, copy_function=copy_branded_file)
            logger.info("workdir: restored skill %s (its feature is on again)", skill_name)
        except OSError:
            logger.warning("workdir: could not restore skill %s", skill_name, exc_info=True)


def _reconcile_marketplace_tree(ws: Path, export: Callable[[Path], list[str]]) -> list[str]:
    """Put the caller's whole marketplace in the workspace; return plugin names.

    Not just skills. A plugin ships agents, slash commands, hooks and MCP
    servers too, and the point of a stack is that all of it reaches the agent —
    so what lands here is the filtered marketplace TREE, laid out exactly as the
    served ZIP (`app/chat/marketplace_payload.py`). The runner then registers it
    with the sandbox's own CLI (`claude plugin marketplace add <dir>` +
    `claude plugin install <name>@agnes --scope user`), which is a purely
    offline operation against a local directory — no network, no PAT.

    That is why this exists at all: the previous design ran `agnes
    refresh-marketplace --bootstrap` INSIDE the sandbox, where the clone is
    impossible (the marketplace git endpoint is PAT-gated, the sandbox
    deliberately holds no PAT, and the in-sandbox relay routes no marketplace
    path), so it 401'd behind a `check=False` subprocess and delivered nothing
    while the composer's slash menu advertised the skills anyway. See #1552.

    Runs on every convergence, not only on reinit: `needs_reinit` compares the
    global marketplace-ingest SHA and the Agnes version, neither of which moves
    when THIS user subscribes to a plugin.
    """
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR

    names = export(ws / MARKETPLACE_TREE_SUBDIR)
    _enable_stack_plugins(ws, names)
    return names


def _enable_stack_plugins(ws: Path, names: list[str]) -> None:
    """Write `enabledPlugins` for the stack into the workspace settings.

    `claude plugin install --scope user` records the install in the CLI's own
    HOME registry but does NOT enable the plugin for the project, so without
    this every stack plugin loads disabled. Same contract as the analyst-side
    writer (`cli/commands/refresh_marketplace.py::_enable_plugins_in_workspace_
    settings`), including its two asymmetries: the stack is the source of truth,
    so a locally disabled stack plugin is re-enabled; and only `@agnes` keys are
    ours to prune — an entry from another marketplace is never touched.

    Idempotent: writes only when something actually changed, because this file
    rides the workspace upload on every spawn.
    """
    import json

    from app.chat.marketplace_payload import MARKETPLACE_NAME

    settings_path = ws / ".claude" / "settings.json"
    try:
        cfg = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    except (OSError, ValueError):
        logger.warning("workdir: %s is not valid JSON; skipping plugin enable", settings_path)
        return
    if not isinstance(cfg, dict):
        logger.warning("workdir: %s top-level is not an object; skipping plugin enable", settings_path)
        return
    enabled = cfg.setdefault("enabledPlugins", {})
    if not isinstance(enabled, dict):
        logger.warning("workdir: %s enabledPlugins is not an object; skipping plugin enable", settings_path)
        return

    suffix = f"@{MARKETPLACE_NAME}"
    wanted = {f"{name}{suffix}" for name in names}
    changed = False
    for key in sorted(wanted):
        if enabled.get(key) is not True:
            enabled[key] = True
            changed = True
    for key in [k for k in list(enabled) if k.endswith(suffix) and k not in wanted]:
        del enabled[key]
        changed = True

    if not changed:
        return
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        logger.info("workdir: enabled %d stack plugin(s) in %s", len(wanted), settings_path)
    except OSError:
        logger.warning("workdir: could not write %s", settings_path, exc_info=True)


def _prune_disabled_feature_skills(ws: Path) -> None:
    """Remove bundled skills whose feature is off on THIS instance.

    Runs after the template copy rather than filtering the copy itself: the
    workspace is converged repeatedly, and an operator who turns a feature off
    later must see the skill leave. Removal is by directory, so turning the
    flag back on restores it on the next convergence — the bundled tree is the
    source, this only subtracts.

    Called from ``ensure_user_workdir``, on BOTH paths — the one that reinits
    and the one that finds the workspace already current. Placing it inside
    ``run_init`` alone made the sentence above false for every existing
    workspace, because a feature flag is not one of the things ``needs_reinit``
    compares. It also applies in template-OVERRIDE mode: an operator's repo may
    vendor the bundled skill, and a skill for a feature this instance does not
    have is exactly as useless whoever shipped it.

    Best-effort by design. A skill that cannot be removed is a worse outcome
    than the one it causes (the agent wastes a call on a 404), so a failure
    here is logged and the workspace is still usable.
    """
    import shutil

    skills_root = ws / ".claude" / "skills"
    if not skills_root.is_dir():
        return
    for skill_name, gate in _FEATURE_GATED_SKILLS.items():
        if not skill_disabled_on_this_instance(skill_name):
            continue
        section, key = gate[0], gate[1]
        target = skills_root / skill_name
        if not target.is_dir():
            continue
        try:
            shutil.rmtree(target)
            logger.info("workdir: pruned skill %s (%s.%s is off)", skill_name, section, key)
        except OSError:
            logger.warning("workdir: could not prune skill %s", skill_name, exc_info=True)


def _ensure_workspace_provenance_rails(ws: Path) -> None:
    """Append the ```sources contract to an operator-supplied workspace
    ``CLAUDE.md`` that lacks it — best-effort, like every other step that
    touches the template's files. A template with no ``CLAUDE.md`` at all is
    left alone: that is the operator's choice, not a missing section."""
    from app.chat.agent_profile import ensure_provenance_rails

    claude_md = ws / "CLAUDE.md"
    try:
        if claude_md.is_symlink() or not claude_md.is_file():
            return
        text = claude_md.read_text(encoding="utf-8")
        patched = ensure_provenance_rails(text)
        if patched != text:
            claude_md.write_text(patched, encoding="utf-8")
            logger.info("workdir: appended provenance rails to the template CLAUDE.md")
    except (OSError, UnicodeDecodeError):
        logger.warning("workdir: could not append provenance rails to %s", claude_md, exc_info=True)


def _safe_email_dir(email: str) -> str:
    """Email → directory-safe slug. Lowercase, replace non-[a-z0-9_-.@] with '_'."""
    return "".join(c if c.isalnum() or c in "._-@" else "_" for c in email.lower())


def user_root_dir(user_email: str) -> Path:
    from app.utils import get_data_dir

    return get_data_dir().resolve() / "users" / _safe_email_dir(user_email)


def user_uploads_dir(user_email: str) -> Path:
    """Where ``POST /api/chat/uploads`` writes for ``user_email``.

    The one place an uploads directory is resolved from an email: the WRITER
    (``app/api/chat_uploads.py``) and every DELIVERY path — the docker
    provider's symlink (``WORKSPACE_LINK_ENTRIES`` above) and the engine
    provider's tarball + per-turn attachments
    (``app/chat/sandbox_uploads.py``) — go through it. The writer and the
    linker already had to name the same directory or an upload lands
    somewhere no agent can reach; more readers make that a function rather
    than a convention.

    Does NOT create the directory: a reader must be able to ask about a
    workspace that has never received an upload without conjuring one.
    """
    from app.utils import get_data_dir

    return get_data_dir() / "users" / _safe_email_dir(user_email) / "workspace" / UPLOADS_DIRNAME


def _contained_session_dir(root: Path, chat_id: str) -> Path:
    validate_chat_session_id(chat_id)
    resolved_root = root.resolve()
    target = (resolved_root / chat_id).resolve()
    if target.parent != resolved_root:
        raise ValueError("chat id escapes the sessions root")
    return target


def session_dir_for(user_email: str, chat_id: str) -> Path:
    from app.utils import get_data_dir

    return _contained_session_dir(get_data_dir() / "users" / _safe_email_dir(user_email) / "sessions", chat_id)


def _scoring_base() -> Path:
    from app.utils import get_data_dir

    return get_data_dir() / "scoring"


def scoring_root(chat_id: str) -> Path:
    return _contained_session_dir(_scoring_base(), chat_id)


class ScoringPersonaUnavailable(RuntimeError):
    pass


_PLAIN_UPLOAD_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_UPLOAD_ID_RE = re.compile(r"^cup_[0-9a-f]{16}$")


def new_upload_id() -> str:
    return f"cup_{uuid4().hex[:16]}"


def upload_storage_path(user_email: str, upload_id: str, filename: str, storage: str = UPLOAD_STORAGE_BY_ID) -> Path:
    if not isinstance(filename, str) or not _PLAIN_UPLOAD_NAME_RE.fullmatch(filename):
        raise ValueError("invalid upload name")
    uploads = user_uploads_dir(user_email)
    if storage == UPLOAD_STORAGE_FLAT:
        return uploads / filename
    if storage != UPLOAD_STORAGE_BY_ID:
        raise ValueError("unknown upload storage layout")
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.fullmatch(upload_id):
        raise ValueError("invalid upload id")
    return uploads / UPLOADS_OBJECTS_DIRNAME / upload_id / filename


def contained_upload_path(user_email: str, row: dict) -> Path | None:
    try:
        path = upload_storage_path(
            user_email, str(row["id"]), str(row["filename"]), str(row.get("storage") or UPLOAD_STORAGE_FLAT)
        )
        root = user_uploads_dir(user_email).resolve()
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            return None
    except (ValueError, KeyError, OSError, RuntimeError):
        return None
    return path


def remove_upload_storage(user_email: str, row: dict) -> None:
    import shutil

    path = contained_upload_path(user_email, row)
    if path is None:
        return
    if row.get("storage") == UPLOAD_STORAGE_BY_ID:
        shutil.rmtree(path.parent, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


SESSION_UPLOADS_LINKED = "linked"
SESSION_UPLOADS_NO_SESSION = "no_session"


def link_session_uploads(user_email: str, chat_id: str, names: list[str]) -> str:
    for name in names:
        if not isinstance(name, str) or not _PLAIN_UPLOAD_NAME_RE.match(name):
            raise ValueError("invalid upload name")
    sdir = session_dir_for(user_email, chat_id)
    if sdir.is_symlink():
        raise OSError("the session dir is a symlink")
    if not sdir.exists():
        return SESSION_UPLOADS_NO_SESSION
    if not sdir.is_dir():
        raise OSError("the session dir is not a directory")
    target_dir = sdir / UPLOADS_DIRNAME
    if target_dir.is_symlink() or not target_dir.is_dir():
        raise OSError("the session uploads entry is not a directory")
    if target_dir.resolve().parent != sdir:
        raise OSError("the session uploads entry escapes the session dir")
    src_dir = user_uploads_dir(user_email)
    for name in names:
        src = src_dir / name
        if src.is_symlink() or not src.is_file():
            raise OSError("the staged upload is not a regular file")
        os.link(src, target_dir / name)
    return SESSION_UPLOADS_LINKED


class WorkdirManager:
    def __init__(
        self,
        *,
        data_dir: Path,
        repo: ChatRepository,
        bundled_template_dir: Path,
        server_url: str,
        agnes_version: str,
        get_marketplace_sha: Callable[[], str],
        get_template_status: Callable[[], TemplateStatus | None],
        fetch_template_zip: Callable[[], bytes] | None = None,
        render_workspace_prompt: Callable[[str], str | None] | None = None,
        export_marketplace: Callable[[object, Path], list[str]] | None = None,
        marketplace_fingerprint: Callable[[object], str] | None = None,
        materialize_memory_rules: Callable[[str, Path], int] | None = None,
        marketplace_sha_debounce_seconds: int = 0,
        native_session_context: bool = True,
    ) -> None:
        self._data_dir = data_dir
        self._native_session_context = native_session_context
        self._repo = repo
        self._bundled_template_dir = bundled_template_dir
        self._server_url = server_url
        self._agnes_version = agnes_version
        self._get_marketplace_sha = get_marketplace_sha
        self._get_template_status = get_template_status
        self._fetch_template_zip = fetch_template_zip
        # Optional ``user_email -> rendered CLAUDE.md`` hook. When set,
        # ``run_init`` overwrites the workspace CLAUDE.md with the
        # server-rendered analyst prompt (admin Workspace Prompt override or
        # the shipped default), RBAC-filtered for the user — the same content
        # ``agnes init`` writes on a laptop via ``GET /api/welcome``. Keeps
        # cloud chat consistent with a local install instead of diverging onto
        # the static bundled CLAUDE.md. Returns None → keep the static file.
        self._render_workspace_prompt = render_workspace_prompt
        self._export_marketplace = export_marketplace
        self._marketplace_fingerprint = marketplace_fingerprint
        # Optional ``(user_email, workspace) -> file count`` hook: writes the
        # caller's granted corporate memory into ``<workspace>/.claude/rules/
        # km_*.md`` — the channel Claude Code loads as project rules, and the
        # one ``agnes pull`` writes on a laptop. Injected like the two hooks
        # above so this module stays free of DB/RBAC coupling. ``None`` means
        # "no corporate-memory wiring on this instance": nothing is written and
        # nothing on disk is pruned, rather than a half-configured manager
        # deleting rules it cannot re-render.
        self._materialize_memory_rules = materialize_memory_rules
        # Debounce cache for the marketplace-SHA lookup. Operators set
        # ``marketplace_sha_debounce_seconds`` in instance.yaml to bound
        # how often the (potentially-slow) SHA source is consulted; this
        # caches the last value plus the monotonic timestamp it was read.
        self._sha_debounce_seconds = marketplace_sha_debounce_seconds
        self._cached_sha: str | None = None
        self._cached_sha_at: float = 0.0

    def _user_root(self, user_email: str) -> Path:
        return self._data_dir / "users" / _safe_email_dir(user_email)

    def user_workspace(self, user_email: str) -> Path:
        return self._user_root(user_email) / "workspace"

    def user_sessions_root(self, user_email: str) -> Path:
        return self._user_root(user_email) / "sessions"

    def _current_marketplace_sha(self) -> str:
        """Read the marketplace SHA, honouring the debounce window.

        When ``marketplace_sha_debounce_seconds`` is positive, the cached
        SHA is returned for up to that many seconds; subsequent calls
        within the window re-use the cache without invoking the source
        callable. Setting the knob to ``0`` (default) disables caching.
        """
        if self._sha_debounce_seconds <= 0:
            return self._get_marketplace_sha()
        import time as _time

        now_mono = _time.monotonic()
        if self._cached_sha is not None and (now_mono - self._cached_sha_at) < self._sha_debounce_seconds:
            return self._cached_sha
        self._cached_sha = self._get_marketplace_sha()
        self._cached_sha_at = now_mono
        return self._cached_sha

    def _template_override_active(self) -> bool:
        """Is the admin's git template repo authoritative for the workspace?

        Mirrors the condition ``run_init`` branches on, so the two can never
        disagree about which tree owns the workspace.
        """
        status = self._get_template_status()
        return bool(status and status.configured and status.synced and self._fetch_template_zip is not None)

    def agent_workspace_prompt_override(self, session, agent_row: dict | None) -> str | None:
        if self._template_override_active():
            return None
        from app.chat.session_identity import narrowed_reader

        resolved, reader = narrowed_reader(session)
        return self._agent_prompt_override(session, agent_row, session.user_email, resolved, reader)

    def _agent_prompt_override(
        self, session, agent_row: dict | None, user_email: str, resolved: bool, reader
    ) -> str | None:
        from app.chat.agent_profile import graph_enabled_for, with_workspace_rails, workspace_prompt_override
        from app.chat.workspace_prompt import render_sandbox_workspace_prompt

        override = None
        if resolved and agent_row is None:
            rendered = render_sandbox_workspace_prompt(user_email, server_url=self._server_url, access_reader=reader)
            override = (
                with_workspace_rails(rendered, user_email=user_email, session=session)
                if rendered and rendered.strip()
                else None
            )
        elif resolved and agent_row is not None:
            override = workspace_prompt_override(
                agent_row,
                lambda: render_sandbox_workspace_prompt(
                    user_email,
                    server_url=self._server_url,
                    graph_enabled=graph_enabled_for(agent_row),
                    access_reader=reader,
                ),
                narrowed=reader is not None,
                user_email=user_email,
                session=session,
            )
        if override is None and (not resolved or reader is not None):
            return with_workspace_rails(
                brand_template_text(
                    (self._bundled_template_dir / "CLAUDE.md").read_text(encoding="utf-8"),
                    get_instance_brand_short(),
                ),
                user_email=user_email,
                agent_id=(agent_row or {}).get("id"),
                session=session,
            )
        return override

    def needs_reinit(self, user_email: str) -> bool:
        row = self._repo.get_workdir(user_email)
        if row is None:
            return True
        if row.marketplace_sha != self._current_marketplace_sha():
            return True
        if row.agnes_version_at_init != self._agnes_version:
            return True
        # The rendered CLAUDE.md names the server URL, so a workspace
        # initialized under one URL goes stale the moment the operator moves
        # the instance to another — the in-sandbox agent then reads the
        # mismatch between its rails and the host it's reached on as a
        # phishing indicator. The URL at init time lives in the
        # ``.claude/init-complete`` sentinel (written by both init modes);
        # ``None`` means a pre-server_url sentinel or a missing/unreadable
        # one, and a single self-healing reinit re-stamps it.
        # ``.strip()`` on our side too: the sentinel READER strips, so a
        # SERVER_URL carrying stray whitespace would compare unequal forever
        # and reinit the workspace on every single attach. Wasteful rather than
        # destructive (the init path only overwrites template-owned files), but
        # a malformed env var should not cost a full template copy per session.
        if read_sentinel_server_url(self.user_workspace(user_email)) != self._server_url.strip():
            return True
        if self._read_brand_stamp(user_email) != get_instance_brand_short():
            return True
        if self._template_override_active() or self._render_workspace_prompt is None:
            return False
        return self._read_roster_stamp(user_email) != self._roster_fingerprint(user_email)

    @staticmethod
    def _roster_fingerprint(user_email: str) -> str:
        from app.chat.agent_profile import agent_roster_fingerprint

        return agent_roster_fingerprint(user_email)

    def _brand_stamp_path(self, user_email: str) -> Path:
        return self.user_workspace(user_email) / ".claude" / "brand"

    def _read_brand_stamp(self, user_email: str) -> str | None:
        try:
            return self._brand_stamp_path(user_email).read_text(encoding="utf-8").strip()
        except OSError:
            return None

    def _roster_stamp_path(self, user_email: str) -> Path:
        return self.user_workspace(user_email) / ".claude" / "agent-roster"

    def _read_roster_stamp(self, user_email: str) -> str | None:
        try:
            return self._roster_stamp_path(user_email).read_text(encoding="utf-8").strip()
        except OSError:
            return None

    def ensure_user_workdir(self, user_email: str, *, reconcile_marketplace: bool = True) -> Path:
        from app.chat import early_admission

        ws = self.user_workspace(user_email)
        ws.mkdir(parents=True, exist_ok=True)
        sentinel = ws / ".claude" / "init-complete"
        if not sentinel.exists() or self.needs_reinit(user_email):
            early_admission.mark_startup("workspace_init_begin")
            template_sha = self.run_init(user_email, ws)
            self._record_workdir_init(user_email, template_sha)
            early_admission.mark_startup("workspace_init_done")
        sync_workspace_views_rails(ws)
        early_admission.mark_startup("feature_skills_begin")
        _reconcile_feature_gated_skills(
            ws, self._bundled_template_dir, allow_restore=not self._template_override_active()
        )
        early_admission.mark_startup("feature_skills_done")
        if reconcile_marketplace:
            early_admission.mark_startup("personal_marketplace_begin")
            self._reconcile_marketplace(ws, user_email)
            early_admission.mark_startup("personal_marketplace_done")
        else:
            early_admission.mark_startup("personal_marketplace_skipped")
        early_admission.mark_startup("corporate_memory_begin")
        self._reconcile_corporate_memory(ws, user_email)
        early_admission.mark_startup("corporate_memory_done")
        return ws

    def _reconcile_marketplace(self, ws: Path, user_email: str) -> None:
        """Converge this workspace's marketplace tree — best-effort.

        Both convergence branches call it (a fresh workspace and an already-
        initialized one), for the same reason the feature-gate reconcile does:
        a stack change is not something ``needs_reinit`` can see.

        A failure here must never deny someone their chat session — they lose
        their marketplace plugins for this spawn, not the session. The
        composer's menu reads the stack independently, so a persistent failure
        shows up as a menu entry that does nothing; the warning is the
        breadcrumb.
        """
        export = self._export_marketplace
        if export is None:
            return
        try:
            _reconcile_marketplace_tree(ws, lambda dest: export(user_email, dest))
        except Exception:
            logger.warning("workdir: marketplace reconcile failed for %s", user_email, exc_info=True)

    def _reconcile_corporate_memory(self, ws: Path, user_email: str) -> None:
        """Converge this workspace's ``.claude/rules/km_*.md`` — best-effort.

        Both convergence branches call it, for the reason the marketplace
        reconcile gives: an admin approving an item, marking it required or
        granting its domain changes nothing ``needs_reinit`` compares, and the
        next session is when the item has to be there.

        Workspace-level rather than per-session, exactly where ``agnes pull``
        writes on a laptop: the session dir links (or, for a profiled session,
        copies) ``.claude`` from here, so one write reaches every shape of
        session — and the ``km_*.md`` namespace stays one server-managed
        directory with one writer instead of a copy per conversation.

        Co-drive sessions get nothing: ``prepare_ephemeral_session_dir`` links
        no personal workspace by design, and "the caller's granted memory" has
        no single answer for a session several people drive. They reach
        corporate memory through ``knowledge_search``, which is
        intersection-gated.

        A failure must never deny someone their chat session — they lose their
        corporate memory for this spawn, not the session.
        """
        from app.chat import early_admission
        from app.chat.turn_record import mark_user_delivery_pending, record_user_delivery, record_user_delivery_failed

        materialize = self._materialize_memory_rules
        if materialize is None:
            record_user_delivery_failed(user_email)
            return
        early_admission.mark_startup("memory_pending_begin")
        mark_user_delivery_pending(user_email)
        early_admission.mark_startup("memory_pending_done")
        try:
            early_admission.mark_startup("memory_materialize_begin")
            written = materialize(user_email, ws)
            early_admission.mark_startup("memory_materialize_done")
            if written:
                logger.info("workdir: materialized %d corporate-memory rule file(s) for %s", written, user_email)
        except Exception:
            logger.warning("workdir: corporate-memory reconcile failed for %s", user_email, exc_info=True)
            record_user_delivery_failed(user_email)
            return
        early_admission.mark_startup("memory_record_begin")
        record_user_delivery(user_email)
        early_admission.mark_startup("memory_record_done")

    def run_init(
        self,
        user_email: str,
        workspace: Path | None = None,
        *,
        render_workspace_prompt: Callable[[str], str | None] | None = None,
    ) -> str | None:
        ws = workspace or self.user_workspace(user_email)
        render_prompt = render_workspace_prompt or self._render_workspace_prompt
        status = self._get_template_status()
        template_sha = None
        if status and status.configured and status.synced and self._fetch_template_zip is not None:
            # OVERRIDE MODE: the admin's git template repo is authoritative for
            # CLAUDE.md (verbatim, no Jinja2, no RBAC filtering). Mirror the
            # laptop `agnes init`, which in override mode SKIPS the
            # /api/welcome write so the repo's CLAUDE.md wins. So we do NOT
            # overwrite with the Workspace Prompt here. (The git override and
            # /admin/workspace-prompt are mutually exclusive by design — see
            # docs/initial-workspace-override.md.)
            zip_bytes = self._fetch_template_zip()
            initialize_workspace_from_template(
                ws,
                zip_bytes,
                agnes_version=self._agnes_version,
                server_url=self._server_url,
                template_source=status.template_source,
                template_sha=status.template_sha,
            )
            template_sha = status.template_sha
            # The operator's CLAUDE.md is authoritative for everything except
            # the one contract the chat renderer depends on: without the
            # ```sources section every answer with a figure reads "Sources —
            # none declared". Appended only when missing.
            _ensure_workspace_provenance_rails(ws)
        else:
            initialize_default_workspace(
                ws,
                agnes_version=self._agnes_version,
                server_url=self._server_url,
                bundled_template_dir=self._bundled_template_dir,
            )
            # DEFAULT MODE: overwrite the workspace CLAUDE.md with the
            # server-rendered analyst prompt (admin Workspace Prompt override
            # or shipped default), RBAC-filtered for this user — the same
            # content `agnes init` writes on a laptop in default mode.
            # Best-effort: any failure leaves the bundled static CLAUDE.md in
            # place, so the agent always has *some* rails.
            if render_prompt is not None:
                try:
                    rendered = render_prompt(user_email)
                    if rendered and rendered.strip():
                        # An admin's editor-mode prompt replaces the shipped
                        # template, and with it the ```sources section.
                        from app.chat.agent_profile import with_workspace_rails

                        (ws / "CLAUDE.md").write_text(
                            with_workspace_rails(rendered, user_email=user_email), encoding="utf-8"
                        )
                        logger.info("workdir CLAUDE.md rendered from workspace-prompt: user=%s", user_email)
                except Exception:
                    logger.exception(
                        "run_init: workspace-prompt render failed for %s; keeping static CLAUDE.md",
                        user_email,
                    )
        return template_sha

    def _record_workdir_init(self, user_email: str, template_sha: str | None) -> None:
        stamp = self._roster_stamp_path(user_email)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(self._roster_fingerprint(user_email), encoding="utf-8")
        self._brand_stamp_path(user_email).write_text(get_instance_brand_short(), encoding="utf-8")
        self._repo.upsert_workdir(
            user_email=user_email,
            marketplace_sha=self._current_marketplace_sha(),
            initial_workspace_sha=template_sha,
            agnes_version=self._agnes_version,
        )
        logger.info("workdir initialized: user=%s template_sha=%s", user_email, template_sha)

    def prepare_session_dir(
        self,
        user_email: str,
        chat_id: str,
        *,
        include_personal_override: bool = True,
        profile: ChatProfile | None = None,
        previously_profiled: bool = False,
        claude_md_override: str | None = None,
    ) -> Path:
        """Prepare a regular per-user session directory.

        By default (``include_personal_override=True``) the user's personal
        ``CLAUDE.local.md`` is symlinked into the session dir alongside the
        shared workspace state, so regular per-user sessions carry the
        analyst's personal overrides.

        When ``profile`` is set (authoring-agent sessions), the session is
        specialized: the workspace ``CLAUDE.md`` is replaced by the profile
        persona and a read-only knowledge skill is injected. To avoid writing
        through the ``.claude`` symlink into the *shared* workspace, ``.claude``
        is **copied** (not symlinked) for profiled sessions and ``CLAUDE.md`` is
        written as a real file. The profile is materialized into the workdir
        only — it is never persisted, so no schema migration is involved.
        """
        sessions_root = self.user_sessions_root(user_email)
        _contained_session_dir(sessions_root, chat_id)
        sessions_root.mkdir(parents=True, exist_ok=True)
        sdir = sessions_root / chat_id
        sdir.mkdir(parents=True, exist_ok=True)
        session = self._repo.get_session(chat_id) if self._native_session_context else None
        managed_marketplace = session is not None and self._export_marketplace is not None
        # Symlink shared workspace state into the session dir so
        # claude-agent-sdk resolves .claude/{skills,plugins,agents,commands,hooks}
        # against the per-user workspace.
        ws = self.user_workspace(user_email)
        # Created eagerly, not on first upload: the loop below skips an entry
        # whose target does not exist, so a workspace that had never received
        # an upload got no link — and then a file pasted mid-conversation
        # landed in a directory this session could not see.
        (ws / UPLOADS_DIRNAME).mkdir(parents=True, exist_ok=True)
        (ws / ".claude" / "rules" / AGENT_NOTES_FILENAME).unlink(missing_ok=True)
        from src.source_access.channel_reach import is_channel_session

        channel_session = is_channel_session(session)
        entries = [e for e in WORKSPACE_LINK_ENTRIES if e != "CLAUDE.local.md"]
        if include_personal_override and not channel_session:
            entries.append("CLAUDE.local.md")
        if channel_session:
            entries = [e for e in entries if e not in _CHANNEL_WITHHELD_ENTRIES]
            for withheld in _CHANNEL_WITHHELD_ENTRIES:
                stale = sdir / withheld
                if stale.is_symlink():
                    stale.unlink()
        # A profile owns .claude (copied, see below) and CLAUDE.md (persona) —
        # skip symlinking those two so we don't link-through to the workspace.
        profile_owned = {".claude", "CLAUDE.md"} if profile is not None else set()
        if managed_marketplace:
            profile_owned.add(".claude")
        if profile is None:
            # The session dir is REUSED across respawns (resume, reconnect,
            # or a Discuss session whose reader lost access mid-conversation
            # so ``resolve_session_profile`` now returns None). A prior
            # profiled call left ``.claude``/``CLAUDE.md`` as real files, not
            # symlinks (see ``_materialize_profile``), and the symlink loop
            # below only recreates a link when the path does not already
            # exist — so without this the old persona and its knowledge
            # skill would keep answering after access was revoked. No-op on
            # a session that was never profiled (nothing to remove).
            self._clear_profile_materialization(sdir, previously_profiled=previously_profiled)
        self._apply_claude_md_override(sdir, None if profile is not None else claude_md_override)
        if profile is None and claude_md_override is not None:
            profile_owned.add("CLAUDE.md")
        for entry in entries:
            if entry in profile_owned:
                continue
            if entry == UPLOADS_DIRNAME:
                # Never a whole-directory symlink here (see
                # _sync_visible_uploads): that exposed every upload the user
                # has ever made, in EVERY one of their sessions, regardless
                # of which chat it was attached in — the exact leak TEAG-212
                # closed for the other two delivery paths but missed for this
                # one (#2869).
                self._sync_visible_uploads(sdir, ws, user_email, chat_id)
                continue
            link = sdir / entry
            target = ws / entry
            if not target.exists():
                continue
            if link.is_symlink() and not link.exists():
                # Dangling (e.g. created under a relative DATA_DIR, whose
                # target resolves against the link's own directory): replace
                # it, or the recreate below dies with FileExistsError —
                # exists() follows the link and reports False, so a re-run of
                # this method (post-restart resume) was not idempotent.
                link.unlink()
            if not link.exists():
                link.symlink_to(target)
        if profile is not None:
            self._materialize_profile(sdir, ws, profile, exclude_marketplace=managed_marketplace)
        (sdir / "work").mkdir(exist_ok=True)
        if session is not None:
            from app.chat.session_context import materialize_session_context

            materialize_session_context(
                session, sdir, workspace=ws, conn=self._repo._conn, exclude_marketplace=managed_marketplace
            )
            self.refresh_session_marketplace(session, sdir)
        return sdir

    def _session_marketplace_identity(self, session):
        from app.auth.scoring_identity import session_is_scoring
        from app.chat.session_identity import content_principal, principal_owner_active
        from src.repositories import users_repo

        from src.source_access.channel_reach import is_channel_session

        if session_is_scoring(session):
            return content_principal(session, None)
        if not session.agent_id and not is_channel_session(session):
            return session.user_email
        owner = users_repo().get_by_email(session.user_email)
        identity = content_principal(session, owner)
        return identity if principal_owner_active(identity) else None

    def session_marketplace_user(self, session):
        from src.repositories import users_repo

        identity = self._session_marketplace_identity(session)
        return users_repo().get_by_email(identity) if isinstance(identity, str) else identity

    def refresh_session_marketplace(self, session, session_dir: Path) -> str | None:
        import tempfile

        from app.auth.scoring_identity import run_as_persona
        from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR
        from app.chat.session_context import refresh_session_marketplace

        if self._export_marketplace is None:
            return None
        try:
            identity = (
                None if self.session_runs_without_plugins(session.id) else self._session_marketplace_identity(session)
            )
        except Exception:
            logger.exception("session marketplace identity resolution failed")
            identity = None
        with tempfile.TemporaryDirectory(prefix=".marketplace-", dir=session_dir.parent) as temporary:
            staging = Path(temporary)
            (staging / ".claude").mkdir()
            names = (
                run_as_persona(session, self._export_marketplace, identity, staging / MARKETPLACE_TREE_SUBDIR)
                if identity is not None
                else []
            )
            fingerprint = None
            if self._marketplace_fingerprint is not None:
                fingerprint = ""
                if names:
                    manifest = staging / MARKETPLACE_TREE_SUBDIR / ".claude-plugin/marketplace.json"
                    fingerprint = json.loads(manifest.read_text())["metadata"]["version"]
                    if not isinstance(fingerprint, str) or not fingerprint:
                        raise ValueError("invalid delivered marketplace fingerprint")
            _enable_stack_plugins(staging, names)
            refresh_session_marketplace(session_dir, staging)
            return fingerprint

    def save_session_marketplace_snapshot(
        self, chat_id: str, sandbox_id: str, fingerprint: str, identity: str | None = None
    ) -> None:
        validate_chat_session_id(chat_id)
        if not isinstance(sandbox_id, str) or not sandbox_id:
            raise ValueError("missing sandbox identity")
        record = {"session_id": chat_id, "sandbox_id": sandbox_id, "fingerprint": fingerprint}
        if identity is not None:
            record["identity"] = identity
        root = self._data_dir / "native_runtime"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        temporary = f".{chat_id}-{uuid4().hex}.json"
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
            with os.fdopen(fd, "w") as stream:
                json.dump(record, stream)
            os.replace(temporary, f"{chat_id}.json", src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
            os.close(parent_fd)

    def _computer_plugin_clear_marker(self, chat_id: str) -> Path:
        validate_chat_session_id(chat_id)
        return self._data_dir / "native_runtime" / f"{chat_id}.clear-computer-plugins"

    def require_computer_plugin_clear(self, chat_id: str) -> None:
        marker = self._computer_plugin_clear_marker(chat_id)
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent_fd = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.close(os.open(marker.name, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd))
        finally:
            os.close(parent_fd)

    def computer_plugin_clear_required(self, chat_id: str) -> bool:
        marker = self._computer_plugin_clear_marker(chat_id)
        return marker.is_file() and not marker.is_symlink()

    def computer_plugin_clear_done(self, chat_id: str) -> None:
        self._computer_plugin_clear_marker(chat_id).unlink(missing_ok=True)

    def session_marketplace_identity_key(self, session) -> str | None:
        from app.chat.session_identity import principal_key

        try:
            return principal_key(self._session_marketplace_identity(session))
        except Exception:
            logger.warning("session plugins: identity key unavailable for %s", session.id, exc_info=True)
            return None

    def continue_session_without_plugins(self, chat_id: str) -> None:
        continue_without_plugins(self._data_dir, chat_id)

    def session_runs_without_plugins(self, chat_id: str) -> bool:
        return runs_without_plugins(self._data_dir, chat_id)

    def _clear_without_plugins(self, chat_id: str) -> None:
        marker = _without_plugins_marker(self._data_dir, chat_id)
        if marker.is_symlink() or marker.is_file():
            marker.unlink(missing_ok=True)
            logger.info("session plugins: identity of %s resolves again; plugins return on its next sandbox", chat_id)

    def _readable_session_marketplace_snapshot(self, chat_id: str) -> dict | None:
        try:
            snapshot = self._read_session_marketplace_snapshot(chat_id)
        except (OSError, ValueError) as exc:
            logger.warning("session plugins: launch snapshot of %s unreadable (%s); treating it as stale", chat_id, exc)
            return None
        if snapshot is not None and snapshot.get("session_id") != chat_id:
            logger.warning(
                "session plugins: launch snapshot of %s names another session; treating it as stale", chat_id
            )
            return None
        return snapshot

    def require_session_marketplace_snapshot(
        self, session, sandbox_id: str | None, *, plugin_free_runner_ok: bool = False
    ) -> None:
        from app.auth.scoring_identity import run_as_persona, session_is_scoring
        from app.chat.session_identity import principal_key, unresolved_identity_cause

        if self._marketplace_fingerprint is None:
            return
        validate_chat_session_id(session.id)
        snapshot = self._readable_session_marketplace_snapshot(session.id)
        same_runner = bool(sandbox_id) and snapshot is not None and snapshot.get("sandbox_id") == sandbox_id
        runner_plugin_free = same_runner and snapshot is not None and snapshot.get("fingerprint") == ""
        try:
            identity = self._session_marketplace_identity(session)
            current = run_as_persona(session, self._marketplace_fingerprint, identity) if identity is not None else None
        except Exception:
            logger.warning("session plugins: plugin check of %s failed", session.id, exc_info=True)
            identity, current = None, None
        if identity is None and session_is_scoring(session):
            raise ValueError("session marketplace identity unavailable")
        cause = unresolved_identity_cause(session) if identity is None else None
        if cause is not None:
            if self.session_runs_without_plugins(session.id):
                if runner_plugin_free:
                    return
                raise MarketplaceSnapshotStale("continuing without plugins")
            raise MarketplaceIdentityUnavailable(cause)
        self._clear_without_plugins(session.id)
        if not isinstance(current, str):
            raise MarketplaceSnapshotStale("invalid session marketplace fingerprint")
        if snapshot is None:
            raise MarketplaceSnapshotStale("marketplace launch snapshot missing or unreadable")
        if not isinstance(snapshot.get("fingerprint"), str):
            raise MarketplaceSnapshotStale("invalid marketplace launch snapshot")
        if not same_runner:
            raise MarketplaceSnapshotStale("marketplace launch sandbox mismatch")
        if plugin_free_runner_ok and runner_plugin_free:
            return
        launched_as = snapshot.get("identity")
        if isinstance(launched_as, str) and launched_as != principal_key(identity):
            raise MarketplaceSnapshotStale("session marketplace identity changed")
        if snapshot["fingerprint"] != current:
            raise MarketplaceSnapshotStale("session marketplace changed")

    def _read_session_marketplace_snapshot(self, chat_id: str) -> dict | None:
        try:
            parent_fd = os.open(self._data_dir / "native_runtime", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        try:
            try:
                fd = os.open(f"{chat_id}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "r") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                    raise ValueError("invalid marketplace launch snapshot")
                snapshot = json.loads(stream.read(65537))
        finally:
            os.close(parent_fd)
        if not isinstance(snapshot, dict):
            raise ValueError("invalid marketplace launch snapshot")
        return snapshot

    #: Ownership marker ``_materialize_profile`` drops into the ``.claude``
    #: copy it creates (content: the profile slug). A real ``.claude`` copy is
    #: ALSO made by ``materialize_preview_skill`` and
    #: ``override_session_memory_rules``; only a copy carrying this marker is
    #: the profile's to undo.
    PROFILE_MARKER = ".agnes-profile"

    @classmethod
    def _clear_profile_materialization(cls, sdir: Path, *, previously_profiled: bool = False) -> None:
        """Undo ``_materialize_profile`` on a session that is now unprofiled.

        With the ownership marker present, both profile-owned entries (the
        ``.claude`` copy and the persona ``CLAUDE.md``) are removed so the
        symlink loop re-links the shared defaults; the caller re-applies any
        preview/scope overlay afterwards, as it does on every spawn. A
        preview chat's draft skill and a scoped agent's NARROWED memory rules
        also live in a real ``.claude`` copy, and a reconnect re-prepares
        those sessions with ``profile=None`` too: removing their copy would
        lose the draft and — worse — re-link a scoped agent to its caller's
        full rules. That's what the marker guards against.

        Sessions profiled BEFORE the marker existed have no marker to find,
        but still left a real (non-symlink) ``CLAUDE.md`` carrying the stale
        persona and any subject context (e.g. an artifact id/version) — the
        session dir is reused, not recreated. ``previously_profiled`` (the
        caller knows the session ROW still names a profile even though
        resolution just returned ``None``) covers that legacy case: only the
        real ``CLAUDE.md`` is dropped so the symlink loop re-links the
        workspace default. ``.claude`` is left alone even then — it may hold
        a scoped agent's narrowed rules or a preview skill's draft, and there
        is no marker to tell that apart from a stale profile copy here.
        """
        import shutil

        claude_dir = sdir / ".claude"
        if not claude_dir.is_symlink() and (claude_dir / cls.PROFILE_MARKER).is_file():
            shutil.rmtree(claude_dir)
            claude_md = sdir / "CLAUDE.md"
            if claude_md.exists() and not claude_md.is_symlink():
                claude_md.unlink()
            return
        if previously_profiled:
            claude_md = sdir / "CLAUDE.md"
            if claude_md.exists() and not claude_md.is_symlink():
                claude_md.unlink()

    CLAUDE_MD_OVERRIDE_MARKER = ".agnes-claude-md-override"

    @classmethod
    def _apply_claude_md_override(cls, sdir: Path, claude_md: str | None) -> None:
        claude_md_path = sdir / "CLAUDE.md"
        marker = sdir / cls.CLAUDE_MD_OVERRIDE_MARKER
        if claude_md is None:
            if marker.is_file():
                if not claude_md_path.is_symlink():
                    claude_md_path.unlink(missing_ok=True)
                marker.unlink()
            return
        if claude_md_path.is_symlink():
            claude_md_path.unlink()
        claude_md_path.write_text(claude_md, encoding="utf-8")
        marker.write_text("", encoding="utf-8")

    def sync_session_uploads(self, session_dir: Path, user_email: str, chat_id: str) -> None:
        if session_dir != self.user_sessions_root(user_email) / chat_id:
            return
        self._sync_visible_uploads(session_dir, self.user_workspace(user_email), user_email, chat_id, prune=False)

    @staticmethod
    def _sync_visible_uploads(sdir: Path, ws: Path, user_email: str, chat_id: str, *, prune: bool = True) -> None:
        """Docker sessions mount ``uploads/`` as a real directory of per-file
        HARD LINKS, filtered to what ``chat_id`` may see (TEAG-212) — never
        the whole shared pool the old wholesale directory symlink exposed
        (#2869: the engine-provider delivery paths were scoped, this one was
        not, so a native Docker chat still saw every upload the user ever
        made).

        HARD links, not symlinks: the docker provider bind-mounts this
        directory AT the workspace's own ``uploads`` path (the one thing that
        makes an unfiltered whole-workspace mount safe to keep for
        everything else it carries) — a symlink pointing at a path the mount
        itself now occupies resolves to nothing, since the mount is what a
        container sees AT that path, not the host directory tree behind it.
        A hard link is a second directory entry for the SAME inode: no path
        resolution involved, so it keeps working once the overlay covers the
        very path its target used to name (#2869, round 2). Same filesystem
        as the source by construction (both under DATA_DIR), so this cannot
        cross a device boundary; ``os.link`` failing here would mean DATA_DIR
        itself spans filesystems, which nothing else in this codebase
        supports either.

        Every visible name is unlinked and relinked on EVERY call, never
        left alone because a same-named entry already exists: the session
        dir is agent-writable, and leaving an existing entry untouched let an
        agent substitute its own file or symlink under an allowed name once
        and have THIS method preserve it as looking legitimate on every later
        sync (#2869, round 2 — the forged-link finding). Re-syncing here also
        means restarting or reconnecting a session picks up a file uploaded
        after that session started, though a file pasted mid-turn into an
        ALREADY-RUNNING container is not (yet) picked up without one of
        those — the old wholesale symlink's one guarantee this design does
        not fully restore, traded for the leak it closed.

        A leftover DIRECTORY-level SYMLINK here (from a session prepared
        under the pre-TEAG-212 code, never since resynced) would make
        ``mkdir(exist_ok=True)`` below a silent no-op — it already resolves
        to an existing directory — and every subsequent read/write in this
        method would land on the LIVE SHARED workspace directory it points
        at, so the cleanup loop deletes another chat's uploads outright
        (#2869, round 2). Removed unconditionally before anything else runs.

        Fails closed the same way ``visible_upload_names`` already does: an
        unresolvable visibility table (e.g. a DuckDB-backed instance, where
        it is Postgres-only) means an empty directory, never the whole pool.
        """
        import os
        import shutil

        from app.chat.sandbox_uploads import visible_upload_paths

        uploads_dir = sdir / UPLOADS_DIRNAME
        if uploads_dir.is_symlink():
            uploads_dir.unlink()
        uploads_dir.mkdir(parents=True, exist_ok=True)
        visible = visible_upload_paths(user_email, chat_id)
        for existing in uploads_dir.iterdir() if prune else ():
            if existing.name in visible:
                continue
            # Any type, not just a link this method itself planted: this
            # directory is inside the agent-writable session dir, and the
            # docker provider mounts it verbatim on the NEXT spawn — a
            # regular file the agent left behind under a name that lost
            # visibility (or never had it) must not survive to be mounted
            # again.
            if existing.is_dir() and not existing.is_symlink():
                shutil.rmtree(existing, ignore_errors=True)
            else:
                existing.unlink(missing_ok=True)
        for name, target in visible.items():
            link = uploads_dir / name
            if target.is_symlink() or not target.is_file():
                continue
            if link.exists() or link.is_symlink():
                if link.is_dir() and not link.is_symlink():
                    shutil.rmtree(link, ignore_errors=True)
                else:
                    link.unlink(missing_ok=True)
            os.link(target, link)

    @classmethod
    def _materialize_profile(
        cls, sdir: Path, ws: Path, profile: ChatProfile, *, exclude_marketplace: bool = False
    ) -> None:
        """Copy the workspace ``.claude`` into ``sdir`` and overlay the profile
        persona + knowledge skill, without mutating the shared workspace.

        The workspace's own ``skills/`` is left behind. A profile replaces the
        persona but used to inherit every skill the analyst workspace ships,
        and those are written for a chat USER, not for an author: the
        `agnes-web-guide` skill advertises itself as the thing to load
        "whenever a chat user asks ... how to do something in the UI", which
        is the exact shape of the sentence an owner opens a builder with. The
        persona's "You LEAD" loses to a guide whose whole job is to send the
        reader somewhere else. A profiled session therefore carries
        exactly one skill: its own.
        """
        import shutil

        claude_dst = sdir / ".claude"
        if claude_dst.is_symlink():
            claude_dst.unlink()
        elif claude_dst.is_dir():
            shutil.rmtree(claude_dst)
        claude_src = ws / ".claude"
        if claude_src.exists():
            # Only the top-level `skills/` is dropped — settings, hooks and the
            # session's memory rules are configuration, not a competing voice.
            def _skip_workspace_skills(src: str, names: list[str]) -> set[str]:
                return (
                    ({"skills", "agnes-marketplace"} if exclude_marketplace else {"skills"})
                    if Path(src) == claude_src
                    else set()
                )

            shutil.copytree(claude_src, claude_dst, ignore=_skip_workspace_skills)
        else:
            claude_dst.mkdir(parents=True, exist_ok=True)
        claude_md_path = sdir / "CLAUDE.md"
        if claude_md_path.is_symlink():
            claude_md_path.unlink()
        claude_md_path.write_text(profile.claude_md, encoding="utf-8")
        skill_dir = claude_dst / "skills" / profile.skill_name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(profile.skill_body, encoding="utf-8")
        # Ownership marker: lets a later unprofiled prepare undo exactly this
        # copy and nothing else (see ``_clear_profile_materialization``).
        (claude_dst / cls.PROFILE_MARKER).write_text(profile.slug, encoding="utf-8")

    def override_session_memory_rules(self, sdir: Path, user_email: str, files: dict[str, str]) -> int:
        """Replace the `km_*.md` set inside ONE session's own ``.claude``.

        The workspace-level convergence writes the USER's corporate memory, and
        every plain session of theirs links it — which is right, because those
        sessions run with the user's own authority. A session whose identity
        NARROWS that authority (a scoped agent) must not read the same files:
        the rules are delivered content, and an agent scoped to one memory
        domain that starts its turn holding every rule its caller can reach has
        been handed exactly what its scope was declared to withhold, before any
        tool seam gets a chance to enforce anything.

        So the narrowed set is written HERE, into the session directory, and
        ``.claude`` is forced to be a COPY first — in a plain session it is a
        symlink into the shared workspace, and writing through it would replace
        every other session's rules with this agent's narrower set. Same
        containment (and the same idiom) as :meth:`materialize_preview_skill`.

        ``files`` is the narrowed render. An EMPTY dict is a real answer — the
        agent's scope reaches no corporate memory — and prunes the copied-in
        rules rather than leaving them, which is the whole point.

        Returns the number of files written.
        """
        import shutil

        claude_dst = sdir / ".claude"
        if claude_dst.is_symlink():
            claude_dst.unlink()
            src = self.user_workspace(user_email) / ".claude"
            if src.exists():
                shutil.copytree(src, claude_dst)
        claude_dst.mkdir(parents=True, exist_ok=True)
        from src.memory_rules import write_rule_files

        return write_rule_files(claude_dst / "rules", files)

    #: A draft skill body is a document, but it is also an untrusted string
    #: being written to disk. Bounded here as well as at the API edge.
    MAX_PREVIEW_BODY_CHARS = 40_000

    @staticmethod
    def safe_skill_dirname(raw: str) -> str:
        """A directory name derived from an untrusted draft name.

        The name is NOT sanitized — it is *replaced*. Everything outside
        ``[a-z0-9-]`` is dropped rather than escaped, because the only correct
        set here is the one Claude Code already accepts for a skill directory,
        and an escaping scheme is a thing to get subtly wrong. ``..``, ``/``,
        a leading ``~``, a drive letter and a NUL all vanish by construction
        rather than by being matched.

        An empty or entirely-unusable name falls back rather than raising:
        the author is mid-draft and has every right not to have named it yet.
        """
        keep = [c if (c.isascii() and (c.isalnum() or c == "-")) else "-" for c in raw.strip().lower()]
        slug = "".join(keep)
        while "--" in slug:
            slug = slug.replace("--", "-")
        slug = slug.strip("-")[:64]
        return slug or "draft-skill"

    def materialize_preview_skill(self, sdir: Path, user_email: str, name: str, body: str) -> str:
        """Put ONE draft skill into a session's own ``.claude/skills``.

        This is how a skill that exists nowhere but the author's browser
        becomes invokable: ``app/chat/skills_catalog.py`` only reports what is
        actually on disk in the session's project scope, so a preview has to
        put it there.

        Two containment properties, both load-bearing:

        ``.claude`` is forced to be a COPY. In a plain session it is a symlink
        into the user's shared workspace; writing a draft through it would
        leave the half-finished skill in every future session of theirs. The
        profiled path already copies for the same reason — this reuses it.

        The path is checked after resolution, not before. ``safe_skill_dirname``
        already makes traversal unrepresentable, but the assertion costs
        nothing and is what would catch a future change to that function. A
        failure raises rather than falling back to some other directory.
        """
        import shutil

        claude_dst = sdir / ".claude"
        if claude_dst.is_symlink():
            # Never write through into the shared workspace.
            claude_dst.unlink()
            src = self.user_workspace(user_email) / ".claude"
            if src.exists():
                shutil.copytree(src, claude_dst)
        claude_dst.mkdir(parents=True, exist_ok=True)
        skills_root = claude_dst / "skills"
        skills_root.mkdir(parents=True, exist_ok=True)

        safe = self.safe_skill_dirname(name)
        target = (skills_root / safe).resolve()
        root = skills_root.resolve()
        if root != target and root not in target.parents:
            raise ValueError(f"preview skill path escaped the session workspace: {name!r}")

        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text((body or "")[: self.MAX_PREVIEW_BODY_CHARS], encoding="utf-8")
        return safe

    def existing_action_session_dir(self, chat_id: str) -> Path | None:
        _contained_session_dir(self._data_dir / "action_sessions", chat_id)
        base = self._data_dir / "action_sessions"
        root = base / chat_id
        if root.is_symlink() or not root.is_dir():
            return None
        real_base = base.resolve()
        if root.resolve().parent != real_base:
            return None
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            for name in dirnames + filenames:
                entry = Path(dirpath) / name
                if entry.is_symlink():
                    return None
                if entry.is_file() and entry.stat().st_nlink > 1:
                    return None
        return root

    def prepare_action_session_dir(self, chat_id: str, claude_md: str) -> Path:
        import shutil

        _contained_session_dir(self._data_dir / "action_sessions", chat_id)
        root = self._data_dir / "action_sessions" / chat_id
        if root.exists() or root.is_symlink():
            if root.is_symlink():
                root.unlink()
            else:
                shutil.rmtree(root)
        (root / ".claude").mkdir(parents=True)
        (root / "work").mkdir()
        (root / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
        return root

    def prepare_channel_session_dir(self, chat_id: str, claude_md: str, *, reuse: bool = False) -> Path:
        import shutil

        _contained_session_dir(self._data_dir / "channel_sessions", chat_id)
        root = self._data_dir / "channel_sessions" / chat_id
        if reuse and root.is_dir() and not root.is_symlink():
            parent_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            temporary = f".instructions-{uuid4().hex}"
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=parent_fd)
                with os.fdopen(fd, "w") as stream:
                    stream.write(claude_md)
                os.replace(temporary, "CLAUDE.md", src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
                os.close(parent_fd)
            return root
        if root.exists() or root.is_symlink():
            if root.is_symlink():
                root.unlink()
            else:
                shutil.rmtree(root)
        (root / ".claude").mkdir(parents=True)
        (root / "work").mkdir()
        (root / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
        return root

    @staticmethod
    def _remove_scoring_root(chat_id: str) -> None:
        import shutil

        validate_chat_session_id(chat_id)
        entry = _scoring_base() / chat_id
        if entry.is_symlink():
            entry.unlink()
            return
        target = scoring_root(chat_id)
        if target.is_dir():
            shutil.rmtree(target)

    def prepare_scoring_session_dir(self, session) -> Path:
        from app.auth.admin_gate import run_with_gate_state
        from app.chat.session_identity import content_principal

        chat_id = session.id
        self._remove_scoring_root(chat_id)
        persona = content_principal(session, None)
        persona_id = persona.get("id") if isinstance(persona, dict) else None
        persona_email = persona.get("email") if isinstance(persona, dict) else None
        if not isinstance(persona_id, str) or not persona_id or not isinstance(persona_email, str) or not persona_email:
            raise ScoringPersonaUnavailable(chat_id)
        try:
            return run_with_gate_state(persona_id, self._build_scoring_session_dir, session, persona)
        except BaseException:
            self._remove_scoring_root(chat_id)
            raise

    def _scoring_agent_profile(self, session, persona: dict) -> tuple[dict | None, ChatProfile | None]:
        agent_id = getattr(session, "agent_id", None)
        if not agent_id:
            return None, None
        from app.chat import agent_profile
        from app.chat.toolset_snapshot import snapshot_for_chat
        from src.repositories import agents_repo

        agent_row = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent_row is None:
            raise ScoringPersonaUnavailable(session.id)
        toolset = snapshot_for_chat(session.id, agent_row, str(persona["id"]), session.surface)
        profile = agent_profile.build_profile(
            agent_row,
            surface=session.surface,
            advertise_memory_write=False,
            user_email=persona["email"],
            toolset=toolset,
            session=session,
        )
        return agent_row, profile

    def _build_scoring_session_dir(self, session, persona: dict) -> Path:
        import shutil

        from app.chat.workspace_prompt import render_sandbox_workspace_prompt, sandbox_reader

        chat_id = session.id
        persona_email = persona["email"]
        reader = sandbox_reader(persona)
        root = scoring_root(chat_id)
        ws = root / "workspace"
        ws.mkdir(parents=True)
        self.run_init(
            persona_email,
            ws,
            render_workspace_prompt=None
            if self._render_workspace_prompt is None
            else lambda email: render_sandbox_workspace_prompt(
                email, server_url=self._server_url, access_reader=reader
            ),
        )
        sync_workspace_views_rails(ws)
        _reconcile_feature_gated_skills(
            ws, self._bundled_template_dir, allow_restore=not self._template_override_active()
        )
        export = self._export_marketplace
        if export is not None:
            try:
                _reconcile_marketplace_tree(ws, lambda dest: export(persona, dest))
            except Exception:
                logger.warning("workdir: marketplace reconcile failed for scoring session %s", chat_id, exc_info=True)
        if self._materialize_memory_rules is not None:
            try:
                self._materialize_memory_rules(persona_email, ws)
            except Exception:
                logger.warning(
                    "workdir: corporate-memory materialize failed for scoring session %s", chat_id, exc_info=True
                )
        (ws / "snapshots").mkdir(exist_ok=True)
        (ws / UPLOADS_DIRNAME).mkdir(exist_ok=True)
        agent_row, profile = self._scoring_agent_profile(session, persona)
        claude_md_override = None
        if agent_row is not None and profile is None and not self._template_override_active():
            claude_md_override = self._agent_prompt_override(session, agent_row, persona_email, True, reader)
        sdir = root / "sessions" / chat_id
        sdir.mkdir(parents=True)
        stored = self._repo.get_session(chat_id) if self._native_session_context else None
        managed_marketplace = stored is not None and self._export_marketplace is not None
        claude_src = ws / ".claude"
        if profile is not None:
            self._materialize_profile(sdir, ws, profile, exclude_marketplace=managed_marketplace)
        elif claude_src.is_dir():
            shutil.copytree(
                claude_src,
                sdir / ".claude",
                symlinks=True,
                ignore=lambda src, names: (
                    {"agnes-marketplace"} if managed_marketplace and Path(src) == claude_src else set()
                ),
            )
        if claude_md_override is not None:
            self._apply_claude_md_override(sdir, claude_md_override)
        for entry in WORKSPACE_LINK_ENTRIES:
            if entry in (".claude", "CLAUDE.local.md"):
                continue
            if entry == "CLAUDE.md" and (profile is not None or claude_md_override is not None):
                continue
            if entry == UPLOADS_DIRNAME:
                (sdir / entry).mkdir()
                continue
            target = ws / entry
            if target.exists():
                (sdir / entry).symlink_to(target)
        (sdir / "work").mkdir()
        if stored is not None:
            from app.chat.session_context import materialize_session_context

            materialize_session_context(
                stored, sdir, workspace=ws, conn=self._repo._conn, exclude_marketplace=managed_marketplace
            )
            self.refresh_session_marketplace(stored, sdir)
        return sdir

    def purge_scoring_session_dir(self, chat_id: str) -> None:
        self._remove_scoring_root(chat_id)

    def channel_session_ids(self) -> list[str]:
        root = self._data_dir / "channel_sessions"
        if not root.is_dir():
            return []
        return sorted(entry.name for entry in root.iterdir())

    def purge_channel_session_dir(self, chat_id: str) -> None:
        import shutil

        root = self._data_dir / "channel_sessions"
        target = _contained_session_dir(root, chat_id)
        entry = root / chat_id
        if entry.is_symlink():
            entry.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    def purge_user(self, user_email: str) -> int:
        """GDPR hard-delete. Returns file count removed."""
        import shutil

        root = self._user_root(user_email)
        if not root.exists():
            return 0
        count = sum(1 for _ in root.rglob("*") if _.is_file())
        shutil.rmtree(root)
        self._repo.delete_workdir_row(user_email)
        return count
