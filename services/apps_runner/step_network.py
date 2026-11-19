from __future__ import annotations

import contextlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

NETWORK_SUFFIX = "-net"
PROXY_SUFFIX = "-egress"
PROXY_LABEL = "agnes.chat-sandbox-egress"
NETWORK_LABEL = "agnes.chat-sandbox-network"
PROXY_PORT = 3128
PROXY_MEM_LIMIT = "64m"
PROXY_PIDS_LIMIT = 64
PROXY_NANO_CPUS = 250_000_000
PROXY_USER = "65534:65534"
PROXY_READY_SECONDS = 20.0
MAX_HOSTS = 20
MAX_LEASE_SECONDS = 24 * 3600
READY_LINE = b"step egress proxy ready"

_HOST_RE = re.compile(
    r"^(?:\*\.)?(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)
_AGNES_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_NO_HEALTHCHECK = {"test": ["NONE"]}

_PROXY_DIR = Path(__file__).resolve().parent.parent / "egress_proxy"
_MODULES = (
    ("services.egress_proxy.authz", "authz.py"),
    ("services.egress_proxy.proxy", "proxy.py"),
    ("services.egress_proxy.step", "step.py"),
)
_BOOTSTRAP = """
import sys, types
for _name in ("services", "services.egress_proxy"):
    _package = types.ModuleType(_name)
    _package.__path__ = []
    sys.modules[_name] = _package
for _name, _source in SOURCES:
    _module = types.ModuleType(_name)
    sys.modules[_name] = _module
    exec(compile(_source, _name, "exec"), _module.__dict__)
sys.modules["services.egress_proxy.step"].main()
"""


def proxy_source() -> str:
    sources = [(module, (_PROXY_DIR / filename).read_text()) for module, filename in _MODULES]
    return f"SOURCES = {sources!r}\n{_BOOTSTRAP}"


def network_name(sandbox: str) -> str:
    return f"{sandbox}{NETWORK_SUFFIX}"


def proxy_name(sandbox: str) -> str:
    return f"{sandbox}{PROXY_SUFFIX}"


def check_spec(raw: Any, *, now: float | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("step_network must be an object")
    hosts = raw.get("hosts")
    if not isinstance(hosts, list) or len(hosts) > MAX_HOSTS:
        raise ValueError(f"step_network.hosts must be a list of at most {MAX_HOSTS} hostnames")
    clean: list[str] = []
    for host in hosts:
        if not isinstance(host, str) or not _HOST_RE.match(host):
            raise ValueError("step_network.hosts holds lowercase DNS names, optionally with a '*.' prefix")
        if host not in clean:
            clean.append(host)
    expires_at = raw.get("expires_at")
    current = time.time() if now is None else now
    if (
        isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
        or not math.isfinite(expires_at)
        or not current < expires_at <= current + MAX_LEASE_SECONDS
    ):
        raise ValueError("step_network.expires_at must be a time within the next 24 hours")
    agnes = raw.get("agnes")
    if not isinstance(agnes, dict):
        raise ValueError("step_network.agnes must name the Agnes server host and port")
    agnes_host, agnes_port = agnes.get("host"), agnes.get("port")
    if not isinstance(agnes_host, str) or not _AGNES_HOST_RE.match(agnes_host):
        raise ValueError("step_network.agnes.host must be a hostname")
    if isinstance(agnes_port, bool) or not isinstance(agnes_port, int) or not 0 < agnes_port < 65536:
        raise ValueError("step_network.agnes.port must be a TCP port")
    return {"hosts": clean, "expires_at": float(expires_at), "agnes": {"host": agnes_host, "port": agnes_port}}


def _remove_container(client, name: str) -> None:
    import docker.errors

    with contextlib.suppress(docker.errors.NotFound):
        client.containers.get(name).remove(force=True)


def _remove_network(client, name: str) -> None:
    import docker.errors

    for network in client.networks.list(names=[name]):
        if getattr(network, "name", None) == name:
            with contextlib.suppress(docker.errors.NotFound):
                network.remove()


def remove(client, sandbox: str) -> None:
    _remove_container(client, proxy_name(sandbox))
    _remove_network(client, network_name(sandbox))


def sweep(client, scope: str) -> None:
    import docker.errors

    if not scope:
        return
    for proxy in client.containers.list(all=True, filters={"label": [PROXY_LABEL, scope]}, ignore_removed=True):
        owner = (proxy.labels or {}).get(PROXY_LABEL, "")
        try:
            client.containers.get(owner)
        except docker.errors.NotFound:
            with contextlib.suppress(Exception):
                proxy.remove(force=True)
    for network in client.networks.list(filters={"label": [NETWORK_LABEL, scope]}):
        with contextlib.suppress(Exception):
            network.reload()
            if not (network.attrs or {}).get("Containers"):
                network.remove()


def _wait_ready(container, deadline: float) -> bool:
    while time.monotonic() < deadline:
        container.reload()
        if container.status in ("exited", "dead"):
            return False
        if READY_LINE in container.logs(stdout=True, stderr=False):
            return True
        time.sleep(0.2)
    return False


def subnets(network) -> list[str]:
    with contextlib.suppress(Exception):
        network.reload()
    config = ((getattr(network, "attrs", None) or {}).get("IPAM") or {}).get("Config") or []
    return [str(entry["Subnet"]) for entry in config if isinstance(entry, dict) and entry.get("Subnet")]


def create(
    client, *, sandbox: str, image: str, owner_network: str, spec: dict[str, Any], marks: dict, scope: str
) -> str:
    net = network_name(sandbox)
    name = proxy_name(sandbox)
    remove(client, sandbox)
    with contextlib.suppress(Exception):
        sweep(client, scope)
    owners = [n for n in client.networks.list(names=[owner_network]) if getattr(n, "name", None) == owner_network]
    owner = owners[0] if owners else client.networks.create(owner_network, driver="bridge")
    step_net = client.networks.create(net, driver="bridge", internal=True, labels={**marks, NETWORK_LABEL: sandbox})
    clients = subnets(step_net)
    if not clients:
        raise RuntimeError("step_network_subnet_unknown")
    proxy = client.containers.create(
        image,
        name=name,
        entrypoint=["python3", "-I", "-S", "-c", proxy_source()],
        command=[],
        environment={
            "STEP_EGRESS_HOSTS": json.dumps(spec["hosts"]),
            "STEP_EGRESS_EXPIRES_AT": repr(spec["expires_at"]),
            "STEP_EGRESS_AGNES_HOST": spec["agnes"]["host"],
            "STEP_EGRESS_AGNES_PORT": str(spec["agnes"]["port"]),
            "STEP_EGRESS_CLIENT_NETWORKS": json.dumps(clients),
        },
        labels={**marks, PROXY_LABEL: sandbox},
        network=net,
        user=PROXY_USER,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        read_only=True,
        mem_limit=PROXY_MEM_LIMIT,
        nano_cpus=PROXY_NANO_CPUS,
        pids_limit=PROXY_PIDS_LIMIT,
        healthcheck=_NO_HEALTHCHECK,
        extra_hosts={"host.docker.internal": "host-gateway"},
        log_config={"type": "json-file"},
    )
    owner.connect(proxy)
    proxy.start()
    if not _wait_ready(proxy, time.monotonic() + PROXY_READY_SECONDS):
        remove(client, sandbox)
        raise RuntimeError("step_network_proxy_failed")
    return name
