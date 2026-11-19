from __future__ import annotations

from dataclasses import dataclass

from app import instance_config
from app.switches import switch_value
from app.version import APP_VERSION


@dataclass(frozen=True)
class ComputerSettings:
    backend: str
    kind: str
    image: str
    image_pinned: bool
    cpus: int
    memory_mb: int
    disk_gb: int
    max_running: int
    max_per_owner: int
    pool_min_free_gb: int
    idle_stop_minutes: int
    terminate_idle_days: int
    runner_url: str


def enabled() -> bool:
    return bool(switch_value("computers"))


def browser_enabled() -> bool:
    return enabled() and bool(switch_value("computer_browser"))


def logins_enabled() -> bool:
    return browser_enabled() and bool(switch_value("computer_logins"))


def teach_enabled() -> bool:
    return browser_enabled() and bool(switch_value("computer_teach"))


def snapshots_enabled() -> bool:
    return enabled() and bool(switch_value("computer_snapshots"))


def screens_enabled() -> bool:
    return browser_enabled() and bool(switch_value("computer_screens"))


def site_link_enabled() -> bool:
    return browser_enabled() and bool(switch_value("computer_site_link"))


def settings() -> ComputerSettings:
    def get(key: str, default):
        value = instance_config.get_value("computers", key, default=default)
        return default if value is None else value

    return ComputerSettings(
        backend=str(get("backend", "incus")),
        kind=str(get("kind", "auto")),
        image=str(get("image", "") or f"agnes-computer/{APP_VERSION.replace('+', '_')}"),
        image_pinned=bool(get("image", "")),
        cpus=int(get("cpus", 2)),
        memory_mb=int(get("memory_mb", 4096)),
        disk_gb=int(get("disk_gb", 20)),
        max_running=int(get("max_running", 5)),
        max_per_owner=int(get("max_per_owner", 10)),
        pool_min_free_gb=int(get("pool_min_free_gb", 5)),
        idle_stop_minutes=int(get("idle_stop_minutes", 60)),
        terminate_idle_days=int(get("terminate_idle_days", 0)),
        runner_url=str(get("runner_url", "http://computers-runner:8791")),
    )
