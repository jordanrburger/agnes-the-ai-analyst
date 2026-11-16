from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time

from services.egress_proxy.authz import Decision, decide
from services.egress_proxy.proxy import EgressProxy

logger = logging.getLogger("step_egress_proxy")

STEP_PORTS = frozenset({80, 443})
LISTEN_PORT = 3128
READY_LINE = "step egress proxy ready"


class StepEgressProxy(EgressProxy):
    def __init__(
        self,
        allow_hosts: list[str],
        *,
        expires_at: float,
        agnes_host: str = "",
        agnes_port: int = 0,
        resolver=None,
        clock=time.time,
    ) -> None:
        super().__init__(allow_hosts, block_private=True, resolver=resolver)
        self._expires_at = expires_at
        self._agnes = (agnes_host.strip().rstrip(".").lower(), agnes_port) if agnes_host and agnes_port else None
        self._resolver = resolver
        self._clock = clock
        self._writers: set[asyncio.StreamWriter] = set()

    def expired(self) -> bool:
        return self._clock() >= self._expires_at

    def decide_step(self, host: str, port: int) -> Decision:
        if self.expired():
            return Decision(False, "the network lease of this workflow step has ended")
        if self._agnes is not None and (host.strip().rstrip(".").lower(), port) == self._agnes:
            return self._vet(host, port, [self._agnes[0]], block_private=False)
        if port not in STEP_PORTS:
            return Decision(False, f"port {port} is not open to workflow steps")
        return self._vet(host, port, self._allow_hosts, block_private=True)

    def _vet(self, host: str, port: int, hosts: list[str], *, block_private: bool) -> Decision:
        if self._resolver is not None:
            return decide(host, port, hosts, block_private=block_private, resolver=self._resolver)
        return decide(host, port, hosts, block_private=block_private)

    async def _decide_off_loop(self, host: str, port: int) -> Decision:
        return await asyncio.to_thread(self.decide_step, host, port)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.expired():
            writer.close()
            return
        self._writers.add(writer)
        try:
            await super().handle(reader, writer)
        finally:
            self._writers.discard(writer)

    def close_all(self) -> None:
        for writer in list(self._writers):
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
        self._writers.clear()


async def serve_until_expiry(proxy: StepEgressProxy, *, host: str = "0.0.0.0", port: int = LISTEN_PORT) -> None:
    server = await asyncio.start_server(proxy.handle, host, port)
    print(READY_LINE, flush=True)
    async with server:
        remaining = proxy._expires_at - proxy._clock()
        if remaining > 0:
            await asyncio.sleep(remaining)
        server.close()
        proxy.close_all()
    logger.info("step egress proxy lease ended")


def config_from_env(environ: dict[str, str]) -> dict:
    hosts = json.loads(environ.get("STEP_EGRESS_HOSTS") or "[]")
    if not isinstance(hosts, list) or not all(isinstance(h, str) for h in hosts):
        raise ValueError("STEP_EGRESS_HOSTS must be a JSON list of hostnames")
    expires_at = float(environ["STEP_EGRESS_EXPIRES_AT"])
    agnes_host = environ.get("STEP_EGRESS_AGNES_HOST", "")
    agnes_port = int(environ.get("STEP_EGRESS_AGNES_PORT") or 0)
    return {"allow_hosts": hosts, "expires_at": expires_at, "agnes_host": agnes_host, "agnes_port": agnes_port}


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        config = config_from_env(dict(os.environ))
    except (KeyError, ValueError) as exc:
        logger.error("step egress proxy refused to start: %s", exc)
        sys.exit(2)
    proxy = StepEgressProxy(**config)
    logger.info(
        "step egress proxy: hosts %s, agnes %s:%s, lease ends at %s",
        ", ".join(config["allow_hosts"]) or "<none>",
        config["agnes_host"] or "-",
        config["agnes_port"] or "-",
        int(config["expires_at"]),
    )
    asyncio.run(serve_until_expiry(proxy))
