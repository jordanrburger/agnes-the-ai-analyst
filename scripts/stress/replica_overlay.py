from __future__ import annotations

import argparse
import sys
from typing import Optional

DESCRIPTION = """\
Write a docker compose overlay that turns a single-container Agnes host into the
multi-replica production shape a capacity test needs:

  api1..apiN   single-process uvicorn replicas (AGNES_ROLE=api), each also reachable
               as api<N>-stream for the separate MCP stream pool
  gateway      AGNES_ROLE=gateway,worker on the agent lane, aliased as app
  worker       heavy, light and ingest lanes; worker-light the light lane only
  redis        the coordination backend the replicas share
  caddy        least_conn over api1..apiN, MCP transport over the stream aliases
               (AGNES_API_UPSTREAM, AGNES_API_STREAM_UPSTREAM)

Every service it adds waits for Postgres and the migrate and data-migrate jobs and gets
the app-state DATABASE_URL, as docker-compose.postgres.yml does for app, so that overlay
(or a variant defining the same services) must come before this one in COMPOSE_FILE.
The standalone app and api services move to a profile nobody enables. The image is
${AGNES_IMAGE_REPO}:${AGNES_TAG} from the host's .env and compose fails when either
is unset. Needs docker compose 2.24 or newer (!reset / !override). The output goes to
stdout; campaign/on_target/setup_target.sh installs it.
"""

SERVICE_HEADER = """\
    extends:
      file: docker-compose.yml
      service: app
    image: ${{AGNES_IMAGE_REPO:?set AGNES_IMAGE_REPO in .env}}:${{AGNES_TAG:?set AGNES_TAG in .env}}
{command}    ports: !reset []
    volumes: !override
      - {data_mount}
      - ./config:/app/config:ro
"""

APP_STATE_ENV = "      - DATABASE_URL=postgresql+psycopg://agnes:${POSTGRES_PASSWORD}@postgres:5432/agnes\n"

APP_STATE_DEPENDS = """\
      postgres:
        condition: service_healthy
      migrate:
        condition: service_completed_successfully
      data-migrate:
        condition: service_completed_successfully
"""

API_COMMAND = "    command: uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'\n"


def worker(name: str, lanes: str, args: argparse.Namespace) -> str:
    return (
        f"  {name}:\n"
        + SERVICE_HEADER.format(data_mount=args.data_mount, command="")
        + f"""\
    environment:
      - AGNES_ROLE=worker
      - AGNES_WORKER_LANES={lanes}
{APP_STATE_ENV}    mem_limit: {args.worker_memory}
    cpus: {args.worker_cpus}
    depends_on: !override
      redis:
        condition: service_healthy
      api1:
        condition: service_healthy
{APP_STATE_DEPENDS}"""
    )


def api(index: int, args: argparse.Namespace) -> str:
    return (
        f"  api{index}:\n"
        + SERVICE_HEADER.format(data_mount=args.data_mount, command=API_COMMAND)
        + f"""\
    environment:
      - AGNES_ROLE=api
      - UVICORN_WORKERS=1
      - WEB_CONCURRENCY=1
{APP_STATE_ENV}    networks:
      default:
        aliases:
          - api
          - api{index}-stream
      agnes-dataapps-internal:
        aliases:
          - app
    mem_limit: {args.api_memory}
    cpus: {args.api_cpus}
    depends_on:
      redis:
        condition: service_healthy
      gateway:
        condition: service_started
{APP_STATE_DEPENDS}"""
    )


def overlay(args: argparse.Namespace) -> str:
    replicas = range(1, args.replicas + 1)
    stream_pool = " ".join(f"api{i}-stream:8000" for i in replicas)
    api_pool = " ".join(f"api{i}:8000" for i in replicas)
    parts = [
        "services:\n",
        '  app:\n    profiles: ["standalone"]\n',
        worker("worker", "heavy,light,ingest", args),
        worker("worker-light", "light", args),
        f"""\
  redis:
    image: {args.redis_image}
    command: ["redis-server", "--save", "", "--appendonly", "no"]
    restart: always
    mem_limit: {args.redis_memory}
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 12
""",
        "  gateway:\n"
        + SERVICE_HEADER.format(data_mount=args.data_mount, command="")
        + f"""\
    environment:
      - AGNES_ROLE=gateway,worker
      - AGNES_WORKER_LANES=agent
{APP_STATE_ENV}    networks:
      default:
        aliases:
          - app
    mem_limit: {args.gateway_memory}
    cpus: {args.gateway_cpus}
    depends_on:
      redis:
        condition: service_healthy
{APP_STATE_DEPENDS}""",
        '  api:\n    profiles: ["standalone"]\n',
        *(api(i, args) for i in replicas),
        f"""\
  scheduler:
    environment:
      - API_URL=http://api:8000
    depends_on: !override
      api1:
        condition: service_healthy
{APP_STATE_DEPENDS}""",
        f"""\
  caddy:
    stop_grace_period: 2s
    environment:
      - AGNES_GATEWAY_UPSTREAM=gateway:8000
      - AGNES_API_FAIL_DURATION={args.fail_duration}
      - AGNES_API_STREAM_UPSTREAM={stream_pool}
      - AGNES_API_UPSTREAM={api_pool}
    depends_on: !override
      api1:
        condition: service_started
      gateway:
        condition: service_started
""",
    ]
    return "".join(parts)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--replicas", type=int, required=True, help="api replicas")
    parser.add_argument("--data-mount", required=True, help="the host's /data mount, e.g. /data:/data or data:/data")
    parser.add_argument("--redis-image", required=True, help="Redis image from a registry the host may pull from")
    parser.add_argument("--api-cpus", default="1.00")
    parser.add_argument("--api-memory", default="6g")
    parser.add_argument("--worker-cpus", default="3.0")
    parser.add_argument("--worker-memory", default="6g")
    parser.add_argument("--gateway-cpus", default="2.0")
    parser.add_argument("--gateway-memory", default="4g")
    parser.add_argument("--redis-memory", default="2g")
    parser.add_argument("--fail-duration", default="3s", help="Caddy passive health fail_duration")
    args = parser.parse_args(argv)
    if args.replicas < 1:
        parser.error("--replicas must be at least 1")
    sys.stdout.write(overlay(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
