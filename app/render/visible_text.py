from __future__ import annotations

import logging
import time
import uuid
from typing import Any
from urllib.parse import quote

from app.render import grants, runner_client
from app.render.policy import RenderRefused, plan_for_reader
from app.render.settings import DEFAULT_WAIT_MS, GRANT_SLACK_S, RUNNER_SLACK_S, settings

logger = logging.getLogger(__name__)

VIEWPORT = {"label": "desktop", "width": 1280, "height": 800}
BUSY_ATTEMPTS = 4
BUSY_WAIT_S = 10.0


class VisibleTextUnavailable(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _reader() -> tuple[str, str]:
    from app.instance_config import artifacts_config, artifacts_origin

    config = artifacts_config()
    host = str(config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise VisibleTextUnavailable("render_reader_unavailable")
    return host, artifacts_origin(host)


def _spec(artifact_id: str, number: int) -> dict[str, Any]:
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    version = artifacts_repo().get_version(artifact_id, number) if artifact else None
    if artifact is None or artifact.get("status") == "trashed" or not version or version.get("state") != "live":
        raise VisibleTextUnavailable("version_not_live")
    host, origin = _reader()
    try:
        plan = plan_for_reader(origin)
    except RenderRefused as exc:
        raise VisibleTextUnavailable(exc.code) from exc
    cfg = settings()
    token = grants.mint_read_aloud(
        artifact_id=artifact_id,
        share_id=str(artifact["share_id"]),
        number=number,
        html_sha256=str(version.get("html_sha256") or ""),
        host=host,
        ttl_s=cfg.timeout_seconds + GRANT_SLACK_S,
    )
    share = quote(str(artifact["share_id"]), safe="")
    return {
        "job_id": uuid.uuid4().hex,
        "targets": [{**VIEWPORT, "url": f"{origin}/p/{share}/v/{number}/embed?{grants.GRANT_PARAM}={token}"}],
        "allow_hosts": list(plan.allow_hosts),
        "allow_ports": list(plan.allow_ports) if plan.allow_ports is not None else None,
        "block_private": plan.block_private,
        "wait_ms": DEFAULT_WAIT_MS,
        "timeout_s": cfg.timeout_seconds,
        "color_scheme": "light",
        "full_page": False,
        "capacity": cfg.max_concurrent,
        "extract": "blocks",
        "screenshot": False,
        "limits": {
            "memory_mb": cfg.browser_memory_mb,
            "cpus": cfg.browser_cpus,
            "pids": cfg.browser_pids,
            "tmp_mb": cfg.browser_tmp_mb,
        },
    }


def _run(artifact_id: str, number: int) -> dict[str, Any]:
    for attempt in range(BUSY_ATTEMPTS):
        spec = _spec(artifact_id, number)
        try:
            return runner_client.run(spec, timeout=spec["timeout_s"] + RUNNER_SLACK_S)
        except runner_client.RenderRunnerError as exc:
            if exc.code != "render_runner_busy" or attempt == BUSY_ATTEMPTS - 1:
                raise VisibleTextUnavailable(exc.code) from exc
        time.sleep(BUSY_WAIT_S)
    raise VisibleTextUnavailable("render_runner_busy")


def _items(result: Any) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(result, dict) or not result.get("ok"):
        code = str(result.get("error") or "browser_failed") if isinstance(result, dict) else "browser_failed"
        raise VisibleTextUnavailable(code[:64])
    found = result.get("results")
    item = found[0] if isinstance(found, list) and found and isinstance(found[0], dict) else None
    if item is None:
        raise VisibleTextUnavailable("browser_no_output")
    status = item.get("http_status")
    if item.get("timed_out") or item.get("skipped") or not item.get("ready"):
        raise VisibleTextUnavailable("not_ready")
    if not isinstance(status, int) or status >= 400:
        raise VisibleTextUnavailable("http_status")
    blocks = item.get("blocks")
    if not isinstance(blocks, list):
        raise VisibleTextUnavailable("no_blocks")
    return [entry for entry in blocks if isinstance(entry, dict)], item.get("blocks_truncated") is True


def visible_blocks(artifact_id: str, number: int) -> tuple[list[dict[str, Any]], bool]:
    return _items(_run(str(artifact_id), int(number)))
