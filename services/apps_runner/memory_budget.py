from __future__ import annotations

import fcntl
import os
import re
from contextlib import contextmanager

from fastapi import HTTPException


class HostMemoryFull(ValueError):
    pass


def memory_bytes(value):
    if isinstance(value, bool):
        raise TypeError("A bounded Docker memory limit is required")
    match = re.fullmatch(r"([1-9][0-9]*)([bkmgBKMG]?)(?:[bB])?", str(value))
    if not match:
        raise ValueError("A bounded Docker memory limit is required")
    return int(match[1]) * 1024 ** {"": 0, "b": 0, "k": 1, "m": 2, "g": 3}[match[2].lower()]


def check_capacity(client, requested, reserve, replaced_id=None):
    import docker.errors

    total = 0
    runner_ids = set()
    for container in client.containers.list(all=True, ignore_removed=True):
        try:
            container.reload()
        except docker.errors.NotFound:
            continue
        attrs = container.attrs
        state = attrs.get("State") or {}
        if not (state.get("Running") or state.get("Paused") or state.get("Restarting")):
            continue
        labels = (attrs.get("Config") or {}).get("Labels") or {}
        if labels.get("com.docker.compose.service") == "apps-runner":
            runner_ids.add(str(container.id))
        if len(runner_ids) > 1:
            raise ValueError("Independent apps-runner containers cannot share memory admission")
        if str(container.id) == replaced_id:
            continue
        total += memory_bytes((attrs.get("HostConfig") or {}).get("Memory", 0))
    available = int(client.info()["MemTotal"])
    if available <= 0 or total + memory_bytes(requested) + reserve > available:
        raise HostMemoryFull("The host cannot reserve another bounded container")


def _reserve():
    from app.instance_config import get_value

    value = get_value("data_apps", "host_memory_reserve_bytes", default=0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Invalid host memory reserve")
    return value


def helper_memory_options(limit):
    return {"mem_limit": limit} if _reserve() > 0 else {}


@contextmanager
def admission(client, requested, *, replace_name=None, start_container=None, serialize=False):
    import docker.errors

    from app.secrets import _state_dir

    def existing():
        if not replace_name:
            return start_container
        try:
            return client.containers.get(replace_name)
        except docker.errors.NotFound:
            return None

    try:
        reserve = _reserve()
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=503, detail="host_memory_admission_unavailable") from exc
    if reserve == 0 and not serialize:
        yield existing()
        return
    path = _state_dir() / "host-memory-admission.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        old = existing()
        try:
            reserve = _reserve()
            if reserve > 0:
                check_capacity(client, requested, reserve, str(old.id) if old is not None else None)
        except HostMemoryFull as exc:
            raise HTTPException(status_code=503, detail="host_memory_capacity_exceeded") from exc
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise HTTPException(status_code=503, detail="host_memory_admission_unavailable") from exc
        yield old
    finally:
        os.close(descriptor)
