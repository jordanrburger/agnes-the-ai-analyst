from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import signal
import ssl
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional, TextIO
from urllib.parse import urlparse

import certifi
import httpx

DESCRIPTION = """\
Load that runs beside otlp_ingest.py on a disposable test instance.

heavy-queries  open-loop POST /api/query with a CPU-heavy DuckDB range() aggregate,
               so the api replicas spend CPU the way a busy analyst population does;
               one JSONL row per minute (status counts, latency p50/p95).
mcp-streams    holds N long-lived GET /api/mcp/http event streams open, so the
               replicas carry the in-flight streams an MCP client population keeps.
               A stream stays open until the server ends it (a restart, a deploy);
               it is then reopened after a random wait between --reconnect-min and
               --reconnect-max, after --error-backoff when the answer was 4xx/5xx.
               JSONL events: open, end, error, wait, and a tick with the number of
               streams open (open_ok counts 2xx streams only).

Tokens come from a provision.py state file (PATs of service accounts work) or a text
file with one token per line. A state file minted for another host is refused.
"""


def tls_context() -> ssl.SSLContext:
    cafile, capath = os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR")
    if cafile:
        return ssl.create_default_context(cafile=cafile)
    if capath:
        return ssl.create_default_context(capath=capath)
    return ssl.create_default_context(cafile=certifi.where())


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def load_tokens(path: Path, base_url: str) -> list[str]:
    text = path.read_text(encoding="utf-8-sig")
    try:
        raw = json.loads(text)
    except ValueError:
        raw = None
    if isinstance(raw, dict):
        minted_for = str(raw.get("base_url") or "")
        if minted_for and _origin(minted_for) != _origin(base_url):
            raise SystemExit(f"{path} holds tokens minted for {_origin(minted_for)}, not {_origin(base_url)}")
        tokens = [str(i.get("token") or "") for i in raw.get("identities") or []]
        if not all(tokens):
            raise SystemExit(f"{path} has identities without a token; re-provision")
    else:
        tokens = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if not tokens:
        raise SystemExit(f"{path} holds no tokens")
    if not all(" " < ch <= "~" for token in tokens for ch in token):
        raise SystemExit(f"{path} holds a token with whitespace, control or non-ASCII characters")
    return tokens


def check_base_url(base_url: str) -> str:
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path.strip("/") or parsed.query:
        raise SystemExit("--base-url must be an origin such as https://test-host")
    if parsed.username or parsed.password:
        raise SystemExit("--base-url must not carry credentials")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("--base-url must use https for a remote host; tokens are never sent in plain text")
    return base_url.rstrip("/")


def open_output(path: str) -> TextIO:
    out = Path(path)
    if out.exists():
        raise SystemExit(f"{out} already exists; pick a new output path per run")
    return out.open("w", buffering=1)


def percentile(sorted_values: list[float], share: float) -> Optional[float]:
    if not sorted_values:
        return None
    rank = max(1, math.ceil(share * len(sorted_values)))
    return round(sorted_values[rank - 1], 4)


async def heavy_queries(args: argparse.Namespace) -> int:
    base_url = check_base_url(args.base_url)
    tokens = load_tokens(Path(args.tokens), base_url)
    rng = random.Random(args.seed)
    out = open_output(args.out)
    minutes: dict[int, dict[str, Any]] = defaultdict(lambda: {"statuses": Counter(), "latency": [], "open": 0})
    limits = httpx.Limits(max_connections=args.max_connections, max_keepalive_connections=args.max_connections // 5)
    timeout = httpx.Timeout(args.timeout, connect=args.connect_timeout)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with httpx.AsyncClient(
        base_url=base_url, timeout=timeout, limits=limits, trust_env=False, verify=tls_context()
    ) as client:

        async def fire() -> None:
            started = time.time()
            minutes[int(started // 60) * 60]["open"] += 1
            rows = args.rows + rng.randint(0, args.rows_jitter)
            sql = f"SELECT sum(i * {rng.randint(1, 9)}) FROM range({rows}) t(i)"
            try:
                response = await client.post(
                    "/api/query",
                    json={"sql": sql, "limit": 10},
                    headers={"Authorization": f"Bearer {rng.choice(tokens)}"},
                )
                status = str(response.status_code)
            except httpx.HTTPError as exc:
                status = type(exc).__name__
            bucket = minutes[int(started // 60) * 60]
            bucket["statuses"][status] += 1
            bucket["latency"].append(time.time() - started)
            bucket["open"] -= 1

        def flush(final: bool) -> None:
            now = time.time()
            for minute in sorted(minutes):
                if final or (minute + 60 < now and minutes[minute]["open"] == 0):
                    bucket = minutes.pop(minute)
                    latency = sorted(bucket["latency"])
                    out.write(
                        json.dumps(
                            {
                                "minute": minute,
                                "statuses": dict(bucket["statuses"]),
                                "p50": percentile(latency, 0.5),
                                "p95": percentile(latency, 0.95),
                            }
                        )
                        + "\n"
                    )

        end = time.time() + args.duration
        due = time.time()
        last_flush = due
        tasks: set[asyncio.Task[None]] = set()
        while due < end and not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(0.0, due - time.time()))
                break
            except asyncio.TimeoutError:
                pass
            task = asyncio.create_task(fire())
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            due += rng.expovariate(args.rate / 60.0)
            if time.time() - last_flush > 30:
                flush(final=False)
                last_flush = time.time()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=args.timeout + 10)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        for bucket in minutes.values():
            if bucket["open"]:
                bucket["statuses"]["unfinished"] += bucket["open"]
                bucket["open"] = 0
        flush(final=True)
    out.close()
    return 130 if stop.is_set() else 0


async def mcp_streams(args: argparse.Namespace) -> int:
    base_url = check_base_url(args.base_url)
    tokens = load_tokens(Path(args.tokens), base_url)
    out = open_output(args.out)
    rng = random.Random(args.seed)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    open_now = 0
    open_ok = 0

    def log(**record: Any) -> None:
        record["t"] = round(time.time(), 3)
        out.write(json.dumps(record) + "\n")

    async def hold(index: int, client: httpx.AsyncClient, token: str) -> None:
        nonlocal open_now, open_ok
        delay = 0.0
        while not stop.is_set():
            if delay:
                log(ev="wait", i=index, delay=round(delay, 1))
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                    return
                except asyncio.TimeoutError:
                    pass
            opened = time.time()
            status: Optional[int] = None
            try:
                async with client.stream(
                    "GET",
                    "/api/mcp/http",
                    headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
                ) as response:
                    status = response.status_code
                    healthy = 200 <= status < 300
                    open_now += 1
                    open_ok += healthy
                    log(ev="open", i=index, status=status)
                    try:
                        async for _ in response.aiter_bytes():
                            pass
                    finally:
                        open_now -= 1
                        open_ok -= healthy
                log(ev="end", i=index, status=status, held=round(time.time() - opened, 1))
            except httpx.HTTPError as exc:
                log(ev="error", i=index, status=status, err=type(exc).__name__, held=round(time.time() - opened, 1))
            if status is not None and status >= 400:
                delay = args.error_backoff
            else:
                delay = rng.uniform(args.reconnect_min, args.reconnect_max)

    limits = httpx.Limits(max_connections=args.streams + 10, max_keepalive_connections=0)
    timeout = httpx.Timeout(connect=args.connect_timeout, read=None, write=10.0, pool=10.0)
    async with httpx.AsyncClient(
        base_url=base_url, limits=limits, timeout=timeout, trust_env=False, verify=tls_context()
    ) as client:
        holders = []
        for index in range(args.streams):
            if stop.is_set():
                break
            holders.append(asyncio.create_task(hold(index, client, tokens[index % len(tokens)])))
            await asyncio.sleep(args.open_gap)
        deadline = time.time() + args.duration if args.duration else None
        while not stop.is_set() and (deadline is None or time.time() < deadline):
            log(ev="tick", open=open_now, open_ok=open_ok)
            try:
                await asyncio.wait_for(stop.wait(), timeout=args.tick_seconds)
            except asyncio.TimeoutError:
                pass
        interrupted = stop.is_set()
        stop.set()
        for holder in holders:
            holder.cancel()
        await asyncio.gather(*holders, return_exceptions=True)
    out.close()
    return 130 if interrupted else 0


def positive(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    queries = sub.add_parser("heavy-queries", help="open-loop CPU-heavy /api/query load")
    queries.add_argument("--base-url", required=True)
    queries.add_argument("--tokens", required=True, help="provision.py state file or one token per line")
    queries.add_argument("--rate", type=positive, required=True, help="queries per minute")
    queries.add_argument("--rows", type=int, required=True, help="rows the range() aggregate scans")
    queries.add_argument("--rows-jitter", type=int, default=999_999, help="random extra rows per query")
    queries.add_argument("--duration", type=positive, required=True, help="seconds")
    queries.add_argument("--timeout", type=positive, default=60.0, help="per-query timeout, seconds")
    queries.add_argument("--connect-timeout", type=positive, default=10.0)
    queries.add_argument("--max-connections", type=int, default=500)
    queries.add_argument("--seed", type=int, default=11)
    queries.add_argument("--out", required=True, help="JSONL output; must not exist")

    streams = sub.add_parser("mcp-streams", help="hold MCP event streams open")
    streams.add_argument("--base-url", required=True)
    streams.add_argument("--tokens", required=True, help="provision.py state file or one token per line")
    streams.add_argument("--streams", type=int, required=True, help="streams to hold")
    streams.add_argument("--open-gap", type=float, default=0.1, help="seconds between opening streams")
    streams.add_argument("--reconnect-min", type=positive, default=600.0, help="seconds before a reconnect")
    streams.add_argument("--reconnect-max", type=positive, default=3600.0)
    streams.add_argument("--error-backoff", type=positive, default=30.0, help="seconds after a 4xx/5xx answer")
    streams.add_argument("--duration", type=float, default=0.0, help="seconds; 0 holds until SIGTERM")
    streams.add_argument("--tick-seconds", type=positive, default=10.0)
    streams.add_argument("--connect-timeout", type=positive, default=10.0)
    streams.add_argument("--seed", type=int, default=7)
    streams.add_argument("--out", required=True, help="JSONL output; must not exist")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "heavy-queries":
        return asyncio.run(heavy_queries(args))
    if args.reconnect_min > args.reconnect_max:
        raise SystemExit("--reconnect-min must not exceed --reconnect-max")
    return asyncio.run(mcp_streams(args))


if __name__ == "__main__":
    raise SystemExit(main())
