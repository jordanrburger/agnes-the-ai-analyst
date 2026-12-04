from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote
from urllib.request import getproxies

import httpx
from sqlalchemy.exc import IntegrityError

from app.chat.audit import write_audit
from app.chat.workdir import user_root_dir
from app.instance_config import get_instance_brand, get_instance_id
from app.version import APP_VERSION
from src.computers.config import browser_enabled, enabled, settings
from src.computers.errors import ComputerError
from src.computers.runner_client import (
    ComputersRunnerClient,
    ComputersRunnerError,
    ComputersRunnerUnavailable,
    runner_client,
)
from src.repositories import agents_repo, computers_repo, system_secrets_repo, users_repo

DEFAULT_NAME = "My computer"
AGENT_NAME = "Agent"
ComputerSource = Literal["own", "shared", "owner_default", "none"]
VIEW_PORT = 6080
logger = logging.getLogger(__name__)

PROXY_VARIABLES = {"http": "HTTP_PROXY", "https": "HTTPS_PROXY", "no": "NO_PROXY"}
STATE_MAP = {"running": "running", "stopped": "hibernated", "absent": "stopped", "error": "error"}
CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
IMAGE_PREFIX = "agnes-computer/"
CONTAINER_SUFFIX = "/container"


def _token_name(computer_id: str) -> str:
    return f"computers/access_token/{computer_id}"


def _require_enabled() -> None:
    if not enabled():
        raise ComputerError(404, "computers_disabled", "Computers are not enabled on this instance.")


@contextmanager
def _runner_errors(computer: dict | None = None, mark_error: bool = False) -> Iterator[None]:
    try:
        yield
    except ComputersRunnerUnavailable as exc:
        raise ComputerError(503, "computers_runner_unavailable", f"The computers runner is unreachable: {exc}") from exc
    except ComputersRunnerError as exc:
        if exc.detail == "path_refused":
            raise ComputerError(400, "path_refused", "That path is not available in the computer.") from exc
        if exc.detail in ("not_found", "absent"):
            raise ComputerError(404, "not_found", "That does not exist in the computer.") from exc
        if computer is not None and mark_error:
            _update(computer["id"], status="error")
        raise ComputerError(502, "computers_runner_error", str(exc)) from exc


def _update(computer_id: str, **fields: Any) -> dict:
    try:
        return computers_repo().update(computer_id, **fields)
    except KeyError:
        raise ComputerError(404, "computer_not_found", "That computer no longer exists.") from None


def _email(user_id: str) -> str:
    user = users_repo().get_by_id(user_id)
    if not user:
        raise ComputerError(404, "computer_not_found", "The computer's owner no longer exists.")
    return str(user["email"])


def _audit(action: str, computer: dict, actor_user_id: str | None = None, **details: Any) -> None:
    actor = actor_user_id or computer["owner_user_id"]
    write_audit(
        user_email=_email(actor),
        action=action,
        details={"computer_id": computer["id"], "name": computer["name"], **details},
        user_id=actor,
    )


def _resolve_kind(client: ComputersRunnerClient, wanted: str) -> str:
    if wanted == "container":
        return "container"
    with _runner_errors():
        kvm = bool(client.probe().get("kvm"))
    if wanted == "vm" and not kvm:
        raise ComputerError(409, "computer_kind_unavailable", "This host cannot run virtual-machine computers.")
    return "vm" if kvm else "container"


def _flavour(alias: str, kind: str) -> str:
    if kind == "vm" or alias.endswith(CONTAINER_SUFFIX):
        return alias
    return f"{alias}{CONTAINER_SUFFIX}"


def _release(alias: str) -> str:
    return re.split(r"[+_]", alias.removeprefix(IMAGE_PREFIX).removesuffix(CONTAINER_SUFFIX), maxsplit=1)[0]


def _build_order(alias: str) -> tuple[tuple[int, ...], str]:
    version = alias.removeprefix(IMAGE_PREFIX).removesuffix(CONTAINER_SUFFIX)
    return tuple(int(part) for part in re.findall(r"\d+", version)), alias


def _image(client: ComputersRunnerClient | None, kind: str) -> str:
    s = settings()
    wanted = _flavour(s.image, kind)
    if s.image_pinned or client is None:
        return wanted
    with _runner_errors():
        published = [str(alias) for alias in client.probe().get("images") or []]
    return _published_image(published, wanted, kind)


def image_published(probe: dict) -> bool:
    s = settings()
    if s.image_pinned:
        return True
    kind = s.kind if s.kind in ("vm", "container") else ("vm" if probe.get("kvm") else "container")
    published = [str(alias) for alias in probe.get("images") or []]
    return _published_image(published, _flavour(s.image, kind), kind) in published


def _published_image(published: list[str], wanted: str, kind: str) -> str:
    if wanted in published:
        return wanted
    release = _release(APP_VERSION)
    same = [
        alias
        for alias in published
        if alias.startswith(IMAGE_PREFIX)
        and _release(alias) == release
        and alias.endswith(CONTAINER_SUFFIX) == (kind == "container")
    ]
    return max(same, key=_build_order) if same else wanted


def _new_row(owner_user_id: str, name: str, wanted: str, is_default: bool) -> dict:
    s = settings()
    kind = _resolve_kind(runner_client(), wanted)
    image = _image(None, kind)
    return computers_repo().create(owner_user_id, name, kind, image, s.cpus, s.memory_mb, s.disk_gb, is_default)


def ensure_default(owner_user_id: str) -> dict:
    _require_enabled()
    existing = computers_repo().get_default(owner_user_id)
    if existing is not None:
        return existing
    try:
        row = _new_row(owner_user_id, DEFAULT_NAME, settings().kind, True)
    except IntegrityError:
        raced = computers_repo().get_default(owner_user_id)
        if raced is None:
            raise
        return raced
    _audit("computer.create", row, default=True)
    return row


def create(owner_user_id: str, name: str, kind: str | None = None) -> dict:
    _require_enabled()
    _check_limit(owner_user_id)
    wanted = kind or settings().kind
    if wanted not in ("auto", "vm", "container"):
        raise ComputerError(409, "computer_kind_unavailable", f"Unknown computer kind {wanted}.")
    row = _new_row(owner_user_id, name, wanted, False)
    _audit("computer.create", row, default=False)
    return row


def _access_token(computer: dict) -> str:
    name = _token_name(computer["id"])
    vault = system_secrets_repo()
    token = vault.get(name)
    if not token:
        vault.insert_if_absent(name, secrets.token_urlsafe(32))
        token = vault.get(name)
    if computer.get("access_token_ref") != name:
        _update(computer["id"], access_token_ref=name)
    return token


def _spec(computer: dict, image: str) -> dict:
    s = settings()
    root = user_root_dir(_email(computer["owner_user_id"]))
    root.mkdir(parents=True, exist_ok=True)
    proxies = getproxies()
    env = {variable: proxies[key] for key, variable in PROXY_VARIABLES.items() if proxies.get(key)}
    return {
        "kind": computer["kind"],
        "image": image,
        "cpus": computer.get("cpus") or s.cpus,
        "memory_mb": computer.get("memory_mb") or s.memory_mb,
        "disk_gb": computer.get("disk_gb") or s.disk_gb,
        "uid": os.stat(root).st_uid,
        "access_token": _access_token(computer),
        "env": env,
        "shares": [{"source": str(root), "path": str(root), "readonly": False}],
        "labels": {"computer": computer["id"], "owner": computer["owner_user_id"], "instance": get_instance_id()},
        "brand": get_instance_brand(),
        "launcher": browser_enabled(),
    }


def _capacity_error() -> ComputerError:
    s = settings()
    return ComputerError(
        409,
        "computer_capacity",
        f"The host that runs computers is already running {s.max_running} of them, as many as it allows. One "
        f"starts again when another has been idle for {s.idle_stop_minutes} minutes, or an admin can raise the limit.",
    )


def _check_capacity() -> None:
    s = settings()
    if s.max_running <= 0:
        return
    active = [c for c in computers_repo().list_all() if c["status"] in ("starting", "running")]
    if len(active) >= s.max_running:
        raise _capacity_error()


def _admit(computer_id: str) -> dict:
    s = settings()
    if s.max_running <= 0:
        return _update(computer_id, status="starting")
    try:
        row = computers_repo().admit_start(computer_id, s.max_running)
    except KeyError:
        raise ComputerError(404, "computer_not_found", "That computer no longer exists.") from None
    if row is None:
        raise _capacity_error()
    return row


def _limit_error() -> ComputerError:
    limit = settings().max_per_owner
    return ComputerError(
        409,
        "computer_limit_per_owner",
        f"You have reached your limit of {limit} {'computer' if limit == 1 else 'computers'}. An admin can raise it.",
    )


def _check_limit(owner_user_id: str) -> None:
    taken = len(computers_repo().list_for_owner(owner_user_id))
    if computers_repo().get_default(owner_user_id) is None:
        taken += 1
    if taken >= settings().max_per_owner:
        raise _limit_error()


def start_failure_message(code: str) -> str:
    if code == "computer_capacity":
        return (
            "Your computer could not start: the host that runs computers is already running as many as it allows. "
            "Try again once one of them has gone to sleep, or ask an admin to raise the limit."
        )
    if code == "computers_runner_unavailable":
        return (
            "Your computer could not start: the host that runs computers is not reachable right now. "
            "Try again in a few minutes, and tell an admin if it keeps happening."
        )
    if code == "computer_not_ready":
        return "Your computer did not get ready in time. Try again in a minute."
    if code == "computer_plugins_not_cleared":
        return (
            "Your computer could not be prepared with your current plugins. Try again in a minute, "
            "and tell an admin if it keeps happening."
        )
    if code == "computer_limit_per_owner":
        return f"Your computer could not start: {_limit_error().message}"
    if code == "computer_disk_full":
        return (
            "Your computer could not start: its disk is full. Delete files you no longer need on it, or tell an admin "
            "so they can make room on the host; your messages and its home folder are kept."
        )
    return (
        "Your computer could not start. Open it on the Computers page to check it, then try again; "
        "tell an admin if it keeps failing."
    )


def start(computer: dict) -> dict:
    _require_enabled()
    computer = computers_repo().get(computer["id"]) or computer
    client = runner_client()
    image = _image(client, computer["kind"])
    spec = _spec(computer, image)
    previous = computer["status"]
    if previous in ("starting", "running"):
        row = _update(computer["id"], status="starting")
    else:
        row = _admit(computer["id"])
    try:
        with _runner_errors():
            result = client.up(row["incus_name"], spec)
    except ComputerError as exc:
        if exc.code != "computers_runner_error":
            _update(row["id"], status=previous)
            raise
        if not _runs_anyway(client, row["incus_name"]):
            current = computers_repo().get(row["id"])
            if current is None or current["status"] != "running":
                _update(row["id"], status="error")
            raise
        logger.warning("computer %s: start reported %s but the machine runs", row["id"], exc.message)
        result = {}
    _forget_browser_check(row["id"])
    fields: dict[str, Any] = {"status": "running"}
    if result.get("launched"):
        fields["image"] = image
    row = _update(row["id"], **fields)
    computers_repo().touch(row["id"])
    _audit("computer.start", row)
    return row


def _runs_anyway(client: ComputersRunnerClient, name: str) -> bool:
    try:
        return client.status(name).get("state") == "running"
    except (ComputersRunnerError, ComputersRunnerUnavailable):
        return False


def _forget_browser_check(computer_id: str) -> None:
    from src.computers.screens import forget_browser_check

    forget_browser_check(computer_id)


def _refuse_if_busy(computer: dict, client: ComputersRunnerClient) -> None:
    with _runner_errors():
        live = client.list_sessions(computer["incus_name"])
    if live:
        raise ComputerError(409, "computer_busy", "The computer has running sessions; stop them first.")


def hibernate(computer: dict) -> dict:
    client = runner_client()
    _refuse_if_busy(computer, client)
    absent = False
    with _runner_errors():
        try:
            client.stop(computer["incus_name"])
        except ComputersRunnerError as exc:
            if exc.status_code != 404:
                raise
            absent = True
    row = _update(computer["id"], status="stopped" if absent else "hibernated")
    _audit("computer.hibernate", row)
    return row


SNAPSHOT_KEEP = 5
SNAPSHOT_PREFIX = "snap-"


def _snapshot_error(exc: ComputerError) -> ComputerError:
    if exc.code == "not_found":
        return ComputerError(404, "snapshot_not_found", "That snapshot does not exist.")
    return exc


def list_snapshots(computer: dict) -> list[dict]:
    with _runner_errors():
        rows = runner_client().list_snapshots(computer["incus_name"])
    own = [row for row in rows if str(row.get("name", "")).startswith(SNAPSHOT_PREFIX)]
    return sorted(own, key=lambda row: (str(row.get("created_at", "")), row["name"]), reverse=True)


def take_snapshot(computer: dict) -> dict:
    client = runner_client()
    name = f"{SNAPSHOT_PREFIX}{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    try:
        with _runner_errors():
            made = client.create_snapshot(computer["incus_name"], name)
    except ComputerError as exc:
        if exc.code == "not_found":
            raise ComputerError(409, "computer_absent", "The computer has no machine yet; start it first.") from exc
        raise
    with _runner_errors():
        rows = client.list_snapshots(computer["incus_name"])
        own = sorted(
            (row for row in rows if str(row.get("name", "")).startswith(SNAPSHOT_PREFIX)),
            key=lambda row: (str(row.get("created_at", "")), row["name"]),
            reverse=True,
        )
        for old in own[SNAPSHOT_KEEP:]:
            client.delete_snapshot(computer["incus_name"], old["name"])
    return {"name": made.get("name", name), "created_at": made.get("created_at", "")}


def check_restore(computer: dict, snapshot: str) -> None:
    try:
        rows = list_snapshots(computer)
    except ComputerError as exc:
        raise _snapshot_error(exc) from exc
    if all(row.get("name") != snapshot for row in rows):
        raise ComputerError(404, "snapshot_not_found", "That snapshot does not exist.")


def check_reset(computer: dict) -> None:
    _require_enabled()
    if computer["status"] not in ("starting", "running"):
        _check_capacity()


def restore_snapshot(computer: dict, snapshot: str) -> dict:
    client = runner_client()
    _refuse_if_busy(computer, client)
    try:
        with _runner_errors():
            client.restore_snapshot(computer["incus_name"], snapshot)
    except ComputerError as exc:
        mapped = _snapshot_error(exc)
        if mapped is not exc:
            raise mapped from exc
        _forget_browser_check(computer["id"])
        try:
            with _runner_errors():
                state = STATE_MAP.get(str(runner_client().status(computer["incus_name"]).get("state")), "error")
        except ComputerError:
            raise exc from None
        if state != "error" and state != computer["status"]:
            _update(computer["id"], status=state)
        if state not in ("hibernated", "stopped"):
            raise
        raise ComputerError(
            502,
            "restore_incomplete",
            "The restore did not finish and the computer is asleep. Restore the snapshot again before using it.",
        ) from exc
    row = _update(computer["id"], status="hibernated")
    _forget_browser_check(computer["id"])
    return row


def reset(computer: dict) -> dict:
    _require_enabled()
    client = runner_client()
    _refuse_if_busy(computer, client)
    image = _image(client, computer["kind"])
    spec = _spec(computer, image)
    previous = computer["status"]
    admitted = previous not in ("starting", "running")
    if admitted:
        _admit(computer["id"])
    try:
        with _runner_errors(computer, mark_error=True):
            client.rm(computer["incus_name"], True)
    except ComputerError as exc:
        if admitted and exc.code != "computers_runner_error":
            _update(computer["id"], status=previous)
        raise
    try:
        with _runner_errors(computer, mark_error=True):
            client.up(computer["incus_name"], spec)
    except ComputerError as exc:
        if exc.code == "computers_runner_unavailable":
            _update(computer["id"], status="stopped")
        raise
    _forget_browser_check(computer["id"])
    row = _update(computer["id"], status="running", image=image)
    computers_repo().touch(row["id"])
    _audit("computer.reset", row)
    return row


def _forget_logins(computer_id: str, then: Callable[[], None]) -> None:
    from src.computers import logins

    logins.forget_computer(computer_id, then)


def remove(computer: dict) -> None:
    client = runner_client()
    _refuse_if_busy(computer, client)

    def remove_machine() -> None:
        with _runner_errors():
            client.rm(computer["incus_name"], False)

    _forget_logins(computer["id"], remove_machine)
    system_secrets_repo().delete(_token_name(computer["id"]))
    computers_repo().delete(computer["id"])
    _audit("computer.remove", computer)


def terminate(computer: dict, *, reason: str) -> dict:
    client = runner_client()
    _refuse_if_busy(computer, client)
    with _runner_errors():
        client.rm(computer["incus_name"], True)
    _forget_browser_check(computer["id"])
    row = _update(computer["id"], status="stopped")
    _audit("computer.remove", row, reason=reason, home_kept=True)
    return row


def status(computer: dict) -> dict:
    client = runner_client()
    with _runner_errors():
        answer = client.status(computer["incus_name"])
    mapped = STATE_MAP.get(str(answer.get("state")), "error")
    row = computer
    reconcilable = computer["status"] != "starting" or mapped != "error"
    keeps_failure = computer["status"] == "error" and mapped in ("hibernated", "stopped")
    if reconcilable and not keeps_failure and mapped != computer["status"]:
        row = _update(computer["id"], status=mapped)
    return {
        **row,
        "ready": bool(answer.get("ready")),
        "ipv4": answer.get("ipv4"),
        "sessions": answer.get("sessions", 0),
    }


def assign(agent_id: str, computer_id: str, actor_user_id: str) -> None:
    computer = computers_repo().get(computer_id)
    if computer is None or computer["owner_user_id"] != actor_user_id:
        raise ComputerError(404, "computer_not_found", "That computer does not exist.")
    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent["owner_user_id"] != actor_user_id:
        raise ComputerError(403, "agent_not_owned", "Only an agent's owner can give it a computer.")
    computers_repo().assign(agent_id, computer_id, actor_user_id)
    _audit("computer.assign", computer, actor_user_id, agent_id=agent_id)


def unassign(agent_id: str, actor_user_id: str | None = None) -> None:
    current = computers_repo().assignment(agent_id)
    computers_repo().unassign(agent_id)
    if current is None:
        return
    computer = computers_repo().get(current["computer_id"])
    if computer is not None:
        _audit("computer.assign", computer, actor_user_id, agent_id=agent_id, unassigned=True)


def retire_for_deleted_agent(agent_id: str, computer: dict | None) -> None:
    if not enabled():
        return
    computers_repo().unassign(agent_id)
    if computer is None or computer.get("is_default") or computers_repo().assignments_for(computer["id"]):
        return
    try:
        remove(computer)
    except (ComputerError, ComputersRunnerUnavailable) as exc:
        logger.warning("computer %s: left after its agent was deleted: %s", computer["id"], exc)


def _assigned(agent_id: str, owner_user_id: str) -> dict | None:
    link = computers_repo().assignment(agent_id)
    if link is None:
        return None
    computer = computers_repo().get(link["computer_id"])
    if computer is None or computer["owner_user_id"] != owner_user_id:
        logger.debug("agent %s is assigned to a computer its owner does not own", agent_id)
        return None
    return computer


def _pool_free_gb() -> float | None:
    try:
        free = runner_client().probe().get("pool_free_gb")
    except (ComputersRunnerUnavailable, ComputersRunnerError, ComputerError) as exc:
        logger.debug("computers runner probe failed: %s", exc)
        return None
    return float(free) if isinstance(free, int | float) and not isinstance(free, bool) else None


POOL_FULL_GB = 2.0


def pool_out_of_room() -> bool:
    free = _pool_free_gb()
    return free is not None and free < POOL_FULL_GB


def _make_own(agent: dict, owner_user_id: str) -> dict:
    _check_limit(owner_user_id)
    free = _pool_free_gb()
    if free is not None and free < settings().pool_min_free_gb:
        raise ComputerError(409, "computer_no_room", "There is no room on this server for another computer.")
    row = _new_row(owner_user_id, agent.get("name") or AGENT_NAME, settings().kind, False)
    _audit("computer.create", row, agent_id=agent["id"], for_agent=True)
    return row


def _check_owner(agent: dict, owner_user_id: str) -> None:
    _require_enabled()
    if agent.get("owner_user_id") != owner_user_id:
        raise ComputerError(403, "agent_not_owned", "Only an agent's owner can give it a computer.")


def ensure_agent_computer(agent: dict, owner_user_id: str) -> dict:
    _check_owner(agent, owner_user_id)
    existing = _assigned(agent["id"], owner_user_id)
    if existing is not None:
        return existing
    return ensure_default(owner_user_id)


def own_computer(agent: dict, owner_user_id: str) -> dict:
    _check_owner(agent, owner_user_id)
    if agent.get("is_default"):
        return ensure_default(owner_user_id)
    current, source = agent_computer(agent, owner_user_id)
    if current is not None and source == "own" and not current["is_default"]:
        return current
    row = _make_own(agent, owner_user_id)
    assign(agent["id"], row["id"], owner_user_id)
    return row


def _host_has_image(probe: dict) -> bool:
    s = settings()
    if not s.image_pinned:
        return image_published(probe)
    if not s.image.startswith(IMAGE_PREFIX):
        return True
    kind = s.kind if s.kind in ("vm", "container") else ("vm" if probe.get("kvm") else "container")
    return _flavour(s.image, kind) in [str(alias) for alias in probe.get("images") or []]


HOST_READY_RECHECK_SECONDS = 30.0
_host_ready = False
_host_checked_at: float | None = None


def host_ready() -> bool:
    global _host_ready, _host_checked_at
    if _host_ready:
        return True
    now = time.monotonic()
    if _host_checked_at is not None and now - _host_checked_at < HOST_READY_RECHECK_SECONDS:
        return False
    _host_checked_at = now
    if computers_repo().any_started():
        _host_ready = True
        return True
    try:
        probe = runner_client().probe()
    except (ComputersRunnerUnavailable, ComputersRunnerError) as exc:
        logger.info("computers host not set up yet, conversations stay in the docker sandbox: %s", exc)
        return False
    if not _host_has_image(probe):
        logger.info("computers host has no computer image yet, conversations stay in the docker sandbox")
        return False
    _host_ready = True
    logger.info("computers host is ready, new conversations run in computers")
    return True


def computer_for_run(agent: dict | None, person_user_id: str) -> dict | None:
    if not enabled():
        return None
    if agent is not None and agent.get("owner_user_id") == person_user_id:
        return ensure_agent_computer(agent, person_user_id)
    return computers_repo().get_default(person_user_id)


def session_computer_id(session_id: str, person_user_id: str) -> str | None:
    from src.repositories import agents_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    if session is None:
        return None
    agent_id = getattr(session, "agent_id", None)
    agent = agents_repo().get_by_id(agent_id, include_managed=True) if agent_id else None
    if agent is not None and agent.get("owner_user_id") == person_user_id:
        computer = _assigned(agent["id"], person_user_id)
        if computer is not None:
            return computer["id"]
    default = computers_repo().get_default(person_user_id)
    return default["id"] if default else None


def agent_computer(agent: dict, person_user_id: str) -> tuple[dict | None, ComputerSource]:
    if not enabled() or agent.get("owner_user_id") != person_user_id:
        return None, "none"
    computer = _assigned(agent["id"], person_user_id)
    if computer is None:
        return computers_repo().get_default(person_user_id), "owner_default"
    others = [link for link in computers_repo().assignments_for(computer["id"]) if link["agent_id"] != agent["id"]]
    return computer, "shared" if others else "own"


def view_url(computer: dict, path: str = "") -> str:
    segments = path.lstrip("/").split("/")
    if any(ch in path for ch in ("\\", "?", "#", "\x00", "%")) or any(segment in (".", "..") for segment in segments):
        raise ComputerError(400, "bad_view_path", "That is not a valid screen path.")
    port = VIEW_PORT
    from src.computers.config import browser_enabled

    if browser_enabled():
        from src.computers.screens import view_port_index

        index, rest = view_port_index(path)
        if index is not None:
            port = VIEW_PORT + index
            segments = rest.split("/")
    prefix = f"/computers/{computer['incus_name']}/proxy/{port}/"
    target = f"{settings().runner_url}{prefix}" + "/".join(quote(segment, safe="") for segment in segments)
    if not httpx.URL(target).path.startswith(prefix):
        raise ComputerError(400, "bad_view_path", "That is not a valid screen path.")
    return target


def view_headers(computer: dict) -> dict[str, str]:
    try:
        token = _access_token(computer)
    except ComputerError:
        raise
    except Exception as exc:
        raise ComputerError(
            503, "computer_credentials_unavailable", "The computer's access token is unavailable."
        ) from exc
    if not token:
        raise ComputerError(503, "computer_credentials_unavailable", "The computer's access token is unavailable.")
    basic = base64.b64encode(f"agnes:{token}".encode()).decode()
    return {"X-Runner-Token": runner_client().token, "Authorization": f"Basic {basic}"}


def list_files(computer: dict, path: str) -> list[dict]:
    _require_running(computer)
    with _runner_errors():
        return runner_client().list_files(computer["incus_name"], path)


def touch(computer: dict) -> None:
    computers_repo().touch(computer["id"])


def _require_running(computer: dict) -> None:
    if computer["status"] != "running":
        raise ComputerError(409, "computer_not_running", "The computer is not running.")


def _exec(computer: dict, cmd: list[str]) -> tuple[int, bytes, bytes]:
    with _runner_errors():
        return runner_client().exec(computer["incus_name"], cmd, 30)


def list_services(computer: dict) -> list[dict]:
    _require_running(computer)
    code, out, err = _exec(computer, ["docker", "ps", "--format", "{{json .}}"])
    if code != 0:
        raise ComputerError(502, "computers_runner_error", err.decode(errors="replace").strip() or "docker ps failed")
    rows = []
    for line in out.decode(errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        rows.append(
            {
                "name": item.get("Names", ""),
                "image": item.get("Image", ""),
                "status": item.get("Status", ""),
                "ports": item.get("Ports", ""),
            }
        )
    return rows


def stop_service(computer: dict, container: str) -> None:
    _require_running(computer)
    if not CONTAINER_NAME_RE.match(container):
        raise ComputerError(400, "bad_container_name", "That is not a valid container name.")
    code, _, err = _exec(computer, ["docker", "stop", container])
    if code != 0:
        raise ComputerError(502, "computers_runner_error", err.decode(errors="replace").strip() or "docker stop failed")


def sweep_idle() -> dict:
    s = settings()
    hibernated: list[str] = []
    terminated: list[str] = []
    busy: list[str] = []
    errors: list[dict] = []

    def failed(computer: dict, code: str) -> None:
        logger.warning("idle sweep: computer %s failed with %s", computer["id"], code)
        errors.append({"computer_id": computer["id"], "code": code})

    for computer in computers_repo().idle_since(s.idle_stop_minutes):
        try:
            hibernate(computer)
        except ComputerError as exc:
            if exc.code == "computer_busy":
                busy.append(computer["id"])
            else:
                failed(computer, exc.code)
        except ComputersRunnerUnavailable:
            failed(computer, "computers_runner_unavailable")
        else:
            hibernated.append(computer["id"])
    if s.terminate_idle_days > 0:
        cutoff = datetime.now(UTC) - timedelta(days=s.terminate_idle_days)
        for computer in computers_repo().list_all():
            if computer["status"] != "hibernated":
                continue
            last = computer.get("last_used_at") or computer["created_at"]
            if datetime.fromisoformat(last) >= cutoff:
                continue
            try:
                terminate(computer, reason="idle")
            except ComputerError as exc:
                failed(computer, exc.code)
            except ComputersRunnerUnavailable:
                failed(computer, "computers_runner_unavailable")
            else:
                terminated.append(computer["id"])
    return {"hibernated": hibernated, "terminated": terminated, "busy": busy, "errors": errors}
