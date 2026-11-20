"""Builders for the upstream python-js runtime contract.

The runtime image reads /data/config.json (dataApp.git + dataApp.secrets) and
never sees the platform: DATA_LOADER_API_URL stays unset by design (spec §2).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlparse

from src.data_apps import sizes
from src.data_apps.identity import data_identity_of

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")

# Slugs that must never be assignable to a data app: each one is a literal
# path segment the web UI (`app/web/router.py`'s `apps_web_router`) or the
# ingress proxy (`app/api/data_apps_proxy.py`) registers directly under
# `/apps/`. A data app named "detail" would collide with the
# `GET /apps/detail/{slug}` web route — its own sub-paths (e.g.
# `/apps/detail/style.css`) would be swallowed by that route instead of
# reaching the proxy. Add any future literal `/apps/<segment>` route here.
#
# "git" is reserved for a different and worse reason: it is not a route but a
# directory. Every app's bare repo lives at `${DATA_DIR}/apps/git/<slug>.git`
# (`src.data_apps.git_repos.repo_path`), while an app's own config directory is
# `${DATA_DIR}/apps/<slug>` — so for slug "git" those two are the same path, and
# `_rmtree_config_dir` deleting "this app's config" would take every other
# app's git history with it.
RESERVED_SLUGS = frozenset({"detail", "git"})
LIVE_BRANCH = "agnes-live"
#: The bridge a hosted app's container joins. It is `internal: true`, so the
#: container has NO default route: what it can reach is what is attached to
#: this bridge, and everything else goes through the egress proxy or nowhere.
#:
#: It used to be `agnes-apps`, shared with `apps-runner` — the one process
#: holding the Docker socket — and with every other app's container. An app
#: runs code its author wrote, so that adjacency was reachable by design
#: (AGN-001 / TEAG-138).
#:
#: `app` is attached too, deliberately: the ingress proxy addresses the
#: container by name, and the app's own data calls go to `AGNES_INTERNAL_URL`.
#: What the app may ASK for there is bounded at the token layer by
#: `app.auth.pat_resolver`'s path allowlist, not by the network.
NETWORK = "agnes-dataapps-internal"
AGNES_INTERNAL_URL = "http://app:8000"

#: Where a container's outbound internet traffic goes. Mirrors what chat
#: sandboxes already do (`app/chat/docker_provider.py::_egress_env`): the env
#: vars are cooperative, the network is the enforcement — a tool that ignores
#: them finds no route rather than open egress.
EGRESS_PROXY_URL = "http://agnes-dataapps-egress:3128"

#: Anti-fork-bomb ceiling applied to every data-app container unless an
#: operator overrides ``data_apps.container_pids_limit`` in instance.yaml.
#: The runtime image's own process tree (nginx + supervisord + the app
#: process + its dependency installer) is a handful of processes; 512 is
#: generous headroom without leaving a compromised app free to fork-bomb
#: the host.
_DEFAULT_PIDS_LIMIT = 512

#: tmpfs mounts supplied ONLY when a read-only rootfs is switched on
#: (``data_apps.container_read_only``, off by default — see
#: :func:`build_container_spec`). This list is the *unverified* half of the
#: sandbox hardening: nobody has booted the shipped runtime image with
#: ``read_only=True``, and its in-container nginx + supervisord write
#: outside both paths below — at least ``/var/run/nginx.pid``,
#: ``/var/log/{nginx,supervisor}``, ``/var/cache/nginx`` and
#: ``/var/run/supervisor.sock``. Whoever turns the knob on has to boot the
#: image and extend this list from what actually fails.
_READ_ONLY_TMPFS = {"/tmp": "", "/app": ""}

_JOB_GIT_HELPER = r"""#!/usr/bin/env python3
import json
import sys
from urllib.parse import unquote, urlsplit

if len(sys.argv) != 2 or sys.argv[1] != "get":
    raise SystemExit(0)
config = json.load(open("/data/config.json"))["dataApp"]["git"]
url = urlsplit(config["repository"])
fields = dict(line.rstrip("\n").split("=", 1) for line in sys.stdin if "=" in line)
if fields.get("protocol") != url.scheme or fields.get("host") != url.netloc.rsplit("@", 1)[-1]:
    raise SystemExit(0)
username = config.get("username") or unquote(url.username or "")
password = config.get("#password") or unquote(url.password or "")
print("username=" + username)
print("password=" + password)
"""

_JOB_CLONE_SCRIPT = r"""import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit, urlunsplit

sha = os.environ["AGNES_JOB_SHA"]
if not re.fullmatch(r"[0-9a-f]{40}", sha):
    raise SystemExit("A job requires the deployed commit hash")
config = json.load(open("/data/config.json"))["dataApp"]["git"]
url = urlsplit(config["repository"])
clean = urlunsplit(url._replace(netloc=url.netloc.rsplit("@", 1)[-1]))
with tempfile.TemporaryDirectory(prefix="agnes-job-git-") as directory:
    helper = Path(directory) / "credential.py"
    helper.write_text(__CREDENTIAL_HELPER__)
    helper.chmod(0o700)
    git = ["git", "-c", "credential.helper=", "-c", "credential.helper=!" + str(helper)]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    subprocess.run([*git, "clone", "--no-checkout", "--", clean, "/app"], env=env, check=True)
    subprocess.run([*git, "-C", "/app", "checkout", "--detach", sha], env=env, check=True)
""".replace("__CREDENTIAL_HELPER__", repr(_JOB_GIT_HELPER))

JOB_BOOTSTRAP = (
    "set -Eeuo pipefail\n"
    "source /usr/local/keboola/functions.sh\n"
    "export_secrets /data/config.json\n"
    "python3 - <<'AGNES_JOB_CLONE'\n" + _JOB_CLONE_SCRIPT + "AGNES_JOB_CLONE\n"
    "if [ -f /app/keboola-config/setup.sh ]; then\n"
    "  chmod +x /app/keboola-config/setup.sh\n"
    "  (cd /app && /app/keboola-config/setup.sh)\n"
    "fi\n"
    "cd /app\n"
    'exec /bin/sh -c "$AGNES_JOB_COMMAND"\n'
)
JOB_KILL_AFTER_S = 30
JOBS_CONFIG_SUBDIR = ".jobs"


def _embed_credentials(url: str, username: str, password: str) -> str:
    """Insert percent-encoded basic-auth credentials after the scheme.

    Idempotent — a URL whose authority already carries credentials is returned
    unchanged. This mirrors the upstream runtime image's own
    ``embed_credentials_in_url`` (``/usr/local/keboola`` ``functions.sh``) with
    one critical difference the image's behavior forces on us: the image only
    embeds ``username``/``#password`` from ``config.json`` into **HTTPS** clone
    URLs and leaves a **plain-HTTP** URL untouched (its own bats suite asserts
    "HTTP URL - no modification"). Agnes serves the internal git backend over
    plain HTTP (``http://app:8000/data-apps.git/<slug>``), so unless we embed
    the token into the URL ourselves the container clones bare, git prompts for
    a username in a non-interactive shell, and the runtime crash-loops with
    ``could not read Username`` (proxy then 502s ``container_unreachable``).
    The image preserves a URL that already has credentials, so this is safe to
    always apply."""
    m = re.match(r"^(https?://)(.*)$", url)
    if not m:
        return url
    scheme, rest = m.group(1), m.group(2)
    authority = rest.split("/", 1)[0]
    if "@" in authority:  # already credentialed — don't double-embed
        return url
    return f"{scheme}{quote(username, safe='')}:{quote(password, safe='')}@{rest}"


def build_config_json(
    app_row: dict,
    *,
    secrets: dict[str, str],
    clone_url: str,
    clone_token: str,
    service_token: str,
    viewer_secret: str,
) -> dict:
    """The runtime `config.json` the apps-runner writes for a container.

    ``viewer_secret`` is the third credential and is required, not defaulted
    — the clone/service conflation below is the argument: a keyword that
    quietly defaults is a keyword a call site quietly forgets. It is the
    per-app HMAC key the container verifies the proxy's ``X-Agnes-Viewer``
    identity assertion with (``app/auth/data_app_viewer.py``), exported as
    ``AGNES_VIEWER_SECRET``; derived from the server signing key and the
    row's ``service_token_id``, so it rotates with the service token.

    ``clone_token`` and ``service_token`` are two different credentials and
    must not be conflated. The clone token is `data-app-git:<slug>`-scoped and
    admitted by exactly one surface — the internal git backend. The service
    token is `data-app:<slug>`-scoped and is what the running app calls the
    Agnes API with.

    They used to share one parameter. When the deploy path was corrected to
    pass the git-scoped token (so the first clone would stop failing), that
    single parameter carried it into ``AGNES_TOKEN`` as well — so every hosted
    app started successfully and was then refused by every data endpoint it
    called. The failure is invisible from the outside: the container is
    healthy, the app renders, and only its data calls 401.
    """
    if app_row["repo_mode"] == "internal":
        branch = app_row["draft_branch"] if app_row.get("is_draft") else LIVE_BRANCH
        # Embed the push token into the repository URL: the runtime image won't
        # add credentials to a plain-HTTP clone URL (see `_embed_credentials`),
        # and Agnes's internal git backend is HTTP. `username`/`#password` are
        # kept too — harmless, and they cover the HTTPS path if the internal
        # URL is ever fronted by TLS.
        git = {
            "repository": _embed_credentials(clone_url, "agnes", clone_token),
            "branch": branch,
            "username": "agnes",
            "#password": clone_token,
        }
    else:
        git = {"repository": app_row["repo_url"], "branch": app_row["repo_branch"] or "main"}
    out_secrets = {f"#{k}": v for k, v in secrets.items()}
    out_secrets["AGNES_TOKEN"] = service_token
    out_secrets["AGNES_VIEWER_SECRET"] = viewer_secret
    out_secrets["AGNES_URL"] = AGNES_INTERNAL_URL
    return {"dataApp": {"git": git, "secrets": out_secrets}}


def egress_env(defaults: dict) -> dict[str, str]:
    """Proxy variables for a container on the no-route-out bridge.

    `NO_PROXY` keeps loopback and the Agnes server off the proxy: `app` is on
    the same bridge, so that call is a direct hop the proxy never sees, and
    routing it through a proxy that denies private addresses would break the
    app's own data access. Everything else — PyPI and npm at boot, and
    whatever external API the app calls — goes to the proxy, which applies its
    own `EGRESS_ALLOW_HOSTS`. That is a static `*` today (`docker-compose.yml`):
    it admits any hostname, and still refuses the metadata endpoints and the
    private ranges, which is the part that matters here.
    """
    if not defaults.get("egress_proxy_url"):
        return {}
    host = urlparse(AGNES_INTERNAL_URL).hostname or ""
    no_proxy = ",".join(x for x in ("127.0.0.1", "localhost", host) if x)
    proxy = str(defaults["egress_proxy_url"])
    return {
        "HTTP_PROXY": proxy,
        "HTTPS_PROXY": proxy,
        "http_proxy": proxy,
        "https_proxy": proxy,
        "NO_PROXY": no_proxy,
        "no_proxy": no_proxy,
        # Node's built-in `fetch` ignores the variables above unless told to
        # honour them, so a Node app would try a direct connection and find no
        # route. pip, npm, curl and the Python HTTP clients need nothing extra.
        "NODE_USE_ENV_PROXY": "1",
    }


def job_container_name(slug: str, run_id: str) -> str:
    return f"agnes-dataapp-{slug}_job-{run_id}"


def job_config_dir(data_dir: str, run_id: str) -> str:
    return f"{data_dir}/apps/{JOBS_CONFIG_SUBDIR}/{run_id}"


def build_job_spec(app_row: dict, job: Mapping[str, Any], *, run_id: str, defaults: dict, data_dir: str) -> dict:
    web = build_container_spec(app_row, defaults=defaults, data_dir=data_dir)
    slug = app_row["slug"]
    shared = ("image", "network", "internal_network", "cache_volume", "mem_limit", "cpus", "pids_limit")
    return {
        **{key: web[key] for key in shared},
        "name": job_container_name(slug, run_id),
        "labels": {
            **web["labels"],
            "agnes.data-app-slug": slug,
            "agnes.data-app-job": str(job["name"]),
            "agnes.data-app-job-run": run_id,
        },
        "config_dir": job_config_dir(data_dir, run_id),
        "env": {
            "PYTHONUNBUFFERED": "1",
            **web["env"],
            "AGNES_JOB_NAME": str(job["name"]),
            "AGNES_JOB_RUN_ID": run_id,
            "AGNES_JOB_SHA": str(job["sha"]),
            "AGNES_JOB_COMMAND": str(job["command"]),
        },
        "entrypoint": [
            "/usr/bin/timeout",
            f"--kill-after={JOB_KILL_AFTER_S}",
            str(int(job["timeout_s"])),
            "/usr/bin/bash",
            "-c",
            JOB_BOOTSTRAP,
        ],
        "read_only": web["read_only"],
        "tmpfs": web["tmpfs"],
    }


def draft_runs_dev_mode(app_row: dict) -> bool:
    if not app_row.get("is_draft") or not app_row.get("parent_app_id"):
        return False
    try:
        from src.data_apps.code_store import has_dev_configs
        from src.data_apps.git_repos import resolve_ref
        from src.repositories import data_apps_repo

        parent = data_apps_repo().get(app_row["parent_app_id"])
        if not parent or not app_row.get("draft_branch"):
            return False
        head = resolve_ref(parent["slug"], f"refs/heads/{app_row['draft_branch']}")
        return bool(head) and has_dev_configs(parent["slug"], head)
    except Exception:
        return False


def build_container_spec(app_row: dict, *, defaults: dict, data_dir: str) -> dict:
    slug = app_row["slug"]
    try:
        env_dict = json.loads(app_row.get("env") or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"data app {slug}: invalid env JSON: {exc}") from exc
    env = {k: str(v) for k, v in env_dict.items()}
    # Platform-owned variables are written AFTER the user's `env` merge so an
    # app-authored value can never override them.
    env["AGNES_URL"] = AGNES_INTERNAL_URL
    env["AGNES_APP_ID"] = app_row["id"]
    # `aud` of the proxy's `X-Agnes-Viewer` assertion is `data-app:<slug>`;
    # the container needs the slug (not just the id) to check it.
    env["AGNES_APP_SLUG"] = slug
    # Which mode the app runs in — `viewer` means the proxy also sends
    # `X-Agnes-Viewer-Token` and the app should query with it.
    env["AGNES_DATA_IDENTITY"] = data_identity_of(app_row)
    env["AGNES_RUN_MODE"] = "draft" if app_row.get("is_draft") else "live"
    env.pop("KBC_APP_MODE", None)
    if draft_runs_dev_mode(app_row):
        env["KBC_APP_MODE"] = "dev"
    env.update(egress_env(defaults))
    image = defaults["runtime_image"]
    if app_row.get("runtime_tag"):
        image = image.rsplit(":", 1)[0] + ":" + app_row["runtime_tag"]
    _, size = sizes.resolve(app_row, defaults)
    read_only = bool(defaults.get("container_read_only", False))
    return {
        "name": f"agnes-dataapp-{slug}",
        "image": image,
        "labels": {"agnes.data-app": app_row["id"]},
        "network": NETWORK,
        "internal_network": True,
        # The container answers for itself, on loopback, so the runner can ask
        # Docker whether it is serving instead of opening a socket to it --
        # which is what let the runner come off the apps' network. Python is
        # the runtime image's own interpreter (data-app-python-js), so this
        # needs nothing installed that is not already there.
        "healthcheck": {
            "test": [
                "CMD",
                "python3",
                "-c",
                "import socket,sys;s=socket.create_connection(('127.0.0.1',8888),timeout=3);s.close()",
            ],
            "interval": 10_000_000_000,
            "timeout": 5_000_000_000,
            "retries": 3,
            "start_period": 30_000_000_000,
        },
        "config_dir": f"{data_dir}/apps/{slug}",
        "cache_volume": f"agnes-dataapp-cache-{slug}",
        "mem_limit": size.mem_limit,
        "cpus": size.cpus,
        "env": env,
        # Defense-in-depth for an internet-facing web server, mirroring the
        # posture `services/apps_runner/sandbox_api.py` already applies to
        # chat sandboxes (cap_drop / no-new-privileges / pids_limit): a data
        # app needs none of the Linux capabilities Docker grants by default,
        # must gain none through a setuid binary, and a compromised one must
        # not be able to fork-bomb the host. Instance-wide, never per-app
        # overridable — an app author picking their own sandbox escape hatch
        # would defeat the point.
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "pids_limit": int(defaults.get("container_pids_limit") or _DEFAULT_PIDS_LIMIT),
        # Read-only root filesystem: OFF by default, deliberately. A read-only
        # rootfs needs a tmpfs list verified against the shipped runtime
        # image, and nobody has booted it that way — that image runs nginx +
        # supervisord, which write to `/var/run`, `/var/log` and
        # `/var/cache/nginx`, none of which `_READ_ONLY_TMPFS` covers — so
        # switching it on blind would very likely crash-loop every hosted
        # app. The knob stays so an operator who HAS booted the image (and
        # extended `_READ_ONLY_TMPFS` from what actually failed) can turn it
        # on; until then the rest of the hardening above ships alone. tmpfs
        # is supplied only in that opt-in case, so the default spec mounts
        # nothing extra and keeps today's filesystem behavior exactly.
        "read_only": read_only,
        "tmpfs": dict(_READ_ONLY_TMPFS) if read_only else {},
    }
