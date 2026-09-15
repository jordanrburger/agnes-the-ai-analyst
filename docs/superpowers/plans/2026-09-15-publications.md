# Publications Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the KBC Artifact Hub into Agnes as "Publications": self-contained HTML/Markdown documents published at a stable link on a dedicated host, with versions, proposals, inline comments, guests, passwords, design systems, and agent surfaces (REST, CLI, MCP, web).

**Architecture:** Postgres-only metadata (`publications`, `publication_versions`, comments, grants, invitations, counters, deletion outbox, design systems) behind PG-only repositories; blobs in the existing S3-compatible `ObjectStore` under a mandatory `publications.object_store` config; one `PublicationsService` used by the main-origin `/api/publications` router and by a second, host-routed reader router that serves `/p/{share_id}` on `publications.host` with an enforced `sandbox` CSP, one-time session handoff, password unlock and guest invitations; worker jobs drain a blob-deletion outbox and reconcile the bucket; CLI, MCP tools and a "Publications" web section are thin clients of the REST API. Pure logic (Markdown build, diff, selectors, DTCG tokens, designkit, page chrome) is ported from the Hub's storage-independent modules.

**Tech Stack:** FastAPI, SQLAlchemy + Alembic (PG-only), boto3 `S3ObjectStore`, `markdown-it-py` + `mdit-py-plugins` + `linkify-it-py` + `markdownify`, `argon2-cffi` (passwords), `app/auth/jwt.py` HS256 tokens (viewer/unlock cookies), slowapi, Typer CLI, FastMCP foundation tools, Jinja2 + vanilla JS, vendored `mermaid.min.js` / `highlight.min.js` (already in `app/web/static/vendor/`), Terraform (GCS bucket + HMAC key), Structurizr C4 DSL.

**Spec:** `docs/superpowers/specs/2026-09-15-publications-design.md` (product decisions: issue #2502). **Port source:** `https://github.com/padak/kbc_ai_artifact` at tag `v0.20.0`, checked out locally at `/Users/padak/github/kbc_ai_artifact` (read-only; never copy its Keboola-specific modules `store.py`, `kbc.py`, `auth.py`, `kbclogin.py`, `statedb.py`, `main.py`).

## Global Constraints

- PG-first ratchet (A3): no `src/db.py` step, no DuckDB repository; repos registered `PG`-only in `src/repositories/__init__.py::_REGISTRY`; routes resolve repos through a dependency so DuckDB answers the typed `501 requires_postgres_backend`; each PG-only route listed in `_PG_ONLY_ROUTE_EXEMPTIONS` of `tests/db_pg/test_get_status_parity_sweep.py` and `tests/db_pg/test_mutation_status_parity_sweep.py`.
- Every new `/api/*` route: a gate (`Depends(get_current_user)` / `require_admin` / `require_resource_access(...)` / the new `require_publication_level(...)` which wraps `get_current_user`), an entry in `tests/test_documentation_api_triple_surface.py::_COHORT` (CLI command + MCP tool) or `_EXEMPT` with a reason, a line in `docs/api-reference.md` §"Publications", an audit posture entry (`src/audit_posture.py::POSTURE` / `READ_POSTURE`), every action in `src/audit_events.py::CATALOG` (or prefix `publication.` / `design_system.` in `DYNAMIC_ACTION_PREFIXES`), writes through `src.audit_helpers.log_safe`.
- Reader host routes are NOT under `/api/*`; they are gated by their own resolver (`app/publications/reader_auth.py`) and listed in `tests/test_route_auth_guard.py::_EXEMPT` is NOT needed because the guard only walks `/api/*` — add a dedicated test that every reader route passes through `resolve_reader_context`.
- Vendor-neutral copy everywhere: hosts are `hub.<agnes-host>` / `agnes.example.com`; no customer names.
- Copy rule: the noun is **Publication**; never "artifact" for a publication in UI strings, docs or tool descriptions ("Publish this chat artifact" is the only sanctioned pairing).
- Web: `--ds-*` tokens only, page CSS in `{% block head_extra %}`, `base_page.html` for list/detail pages, `_chrome_ctx(request, user)` spread into every template context, `.data-table-wrap` around tables, no native `alert/confirm/prompt`.
- Command UX: `--json`, `--limit` with disclosed truncation, no new boolean scope flags, "not found" hints through `cli/query_hints.py`.
- Limits (defaults, all under `publications.limits.*` and editable in `/admin/server-config`): `max_html_bytes` 31457280, `max_versions_per_day` 200, `max_comments_per_hour` 100, `max_live_versions` 50, `max_proposed_versions` 50, `max_concurrent_streams` 32, `max_exports_per_hour` 20, `max_invitations_per_publication` 20, `diff_max_bytes` 2097152. No byte quotas.
- Ids: `publications.id` and `share_id` = `secrets.token_urlsafe(18)`; design systems `ds_` + `token_urlsafe(18)`; comment threads `pct_<16 hex>`, replies `pcr_<16 hex>`, invitations `pin_<16 hex>`, outbox rows `pbd_<16 hex>`.
- Object keys: `publications/{publication_id}/v{n}/index.html`, `publications/{publication_id}/v{n}/source.{md|html}`, `design-systems/{ds_id}/v{n}/bundle.json`, prefixed by `publications.object_store.prefix` (default `agnes/publications`).
- Run tests as `.venv/bin/python -m pytest … -q` from the worktree root. Locally run only `--lane impacted` plus the guards a task names; the full suite is CI's. `scripts/verify_syncmap.py` before every commit that touches a sync-map surface.
- Commit per task, explicit paths (never `git add -A`), message body without AI attribution except the mandated `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` trailer. Do NOT edit `CHANGELOG.md`; the fragment `changelog.d/publications.md` is written once in Task 12.
- The Hub's `frame-ancestors` rule: every reader-host response carries the header set in Task 7 §"headers"; `/p/{share_id}/review/frame` alone uses `frame-ancestors 'self'`.
- Dependency changes (`mdit-py-plugins`, `markdownify`, `linkify-it-py`) go into the `server` extra of `pyproject.toml` in Task 4, followed by `uv lock`; commit `uv.lock`.

---

### Task 1: Configuration, switch, startup guard, object-store extension

**Files:**
- Modify: `app/instance_config.py` (after `distribution_object_store_config`, ~line 2380): add `publications_config()`, `publications_object_store_config()`, `publications_limits()`.
- Modify: `app/switches.py:332` (add `publications` switch after `data_apps`).
- Modify: `docs/feature-flags.md:214` (new row).
- Modify: `config/instance.yaml.example` (new `publications:` block after the `distribution:` block, ~line 2290).
- Modify: `app/startup_guards.py` (add `validate_publications()`), `app/main.py:1099` (call it right after `validate_deployment()`).
- Modify: `src/object_store.py:95-136` (protocol: `list_keys`, `iter_bytes`), `:148-233` (`S3ObjectStore` implementations), plus a second cache pair for the publications store.
- Create: `src/publications/__init__.py` (empty docstring module), `src/publications/store.py` (`publications_object_store()`).
- Test: `tests/test_publications_config.py`, `tests/test_object_store.py` (extend), `tests/test_switches.py` (extend), `tests/test_startup_guards_publications.py`.

**Interfaces:**
- Consumes: `app.instance_config.get_value(*keys, default=None)`, `src.object_store.S3ObjectStore(bucket=…, prefix=…, endpoint_url=…, region=…, access_key=…, secret_key=…)`, `app.startup_guards.DeploymentConfigError`.
- Produces:
  - `app.instance_config.publications_config() -> dict` with keys `enabled: bool`, `host: str`, `external_access: "allow"|"deny"`, `default_visibility: "instance"|"public"`, `reader_menu_default: bool`, `upload_grace_seconds: int`, `invitation_ttl_days: int`. Env overrides: `AGNES_PUBLICATIONS_ENABLED`, `AGNES_PUBLICATIONS_HOST`, `AGNES_PUBLICATIONS_EXTERNAL_ACCESS`.
  - `app.instance_config.publications_object_store_config() -> dict | None` (same shape as `distribution_object_store_config()`, env prefix `AGNES_PUBLICATIONS_OBJECT_STORE_*`, default prefix `agnes/publications`).
  - `app.instance_config.publications_limits() -> dict[str, int]` (the nine keys from Global Constraints with their defaults; also reads `publications.design_systems.*` into `publications_limits()["design_systems"]` as a nested dict with the Hub defaults: `max_bundle_bytes` 2097152, `max_per_owner` 20, `max_versions` 50, `max_versions_per_day` 20, `max_tokens` 5000, `max_token_depth` 16, `max_alias_depth` 32, `max_components` 100, `max_component_bytes` 65536, `max_guidance_bytes` 262144, `max_palette` 12, `max_description_chars` 500, `max_font_links` 4, `font_hosts` `["fonts.googleapis.com"]`).
  - `src.object_store.ObjectStore.list_keys(prefix: str) -> Iterator[str]` and `.iter_bytes(key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]` (raises `KeyError(key)` when missing).
  - `src.publications.store.publications_object_store() -> ObjectStore` (raises `PublicationsStoreUnavailable(RuntimeError)` when not configured; cached; `reset_publications_object_store_cache()` for tests).
  - `app.startup_guards.validate_publications() -> None` raising `DeploymentConfigError("publications_misconfigured: …")`.
  - Switch name `publications`, config key `publications.enabled`, env `AGNES_PUBLICATIONS_ENABLED`, `effect="restart"`, `editable=False`, `lock_reason` naming host + bucket.

- [ ] **Step 1: Write the failing config tests**

`tests/test_publications_config.py`:

```python
import pytest

from app import instance_config as ic


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "AGNES_PUBLICATIONS_ENABLED", "AGNES_PUBLICATIONS_HOST",
        "AGNES_PUBLICATIONS_EXTERNAL_ACCESS", "AGNES_PUBLICATIONS_OBJECT_STORE_BUCKET",
        "AGNES_PUBLICATIONS_OBJECT_STORE_PREFIX", "AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY_ENV",
        "AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY_ENV", "PUB_AK", "PUB_SK",
    ):
        monkeypatch.delenv(var, raising=False)


def test_publications_config_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    cfg = ic.publications_config()
    assert cfg == {
        "enabled": False, "host": "", "external_access": "allow",
        "default_visibility": "instance", "reader_menu_default": True,
        "upload_grace_seconds": 900, "invitation_ttl_days": 90,
    }


def test_publications_config_env_overrides_yaml(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: {"enabled": False, "host": "yaml.example.com"} if k == ("publications",) else default)
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")
    cfg = ic.publications_config()
    assert cfg["enabled"] is True and cfg["host"] == "hub.agnes.example.com"


def test_object_store_config_none_without_bucket(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    assert ic.publications_object_store_config() is None


def test_object_store_config_resolves_indirected_keys(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_BUCKET", "pubs")
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY_ENV", "PUB_AK")
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY_ENV", "PUB_SK")
    monkeypatch.setenv("PUB_AK", "ak")
    monkeypatch.setenv("PUB_SK", "sk")
    cfg = ic.publications_object_store_config()
    assert cfg == {"bucket": "pubs", "endpoint_url": None, "prefix": "agnes/publications", "region": None, "access_key": "ak", "secret_key": "sk"}


def test_limits_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    lim = ic.publications_limits()
    assert lim["max_html_bytes"] == 31457280 and lim["max_versions_per_day"] == 200
    assert lim["max_comments_per_hour"] == 100 and lim["design_systems"]["max_components"] == 100
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/test_publications_config.py -q`
Expected: FAIL with `AttributeError: module 'app.instance_config' has no attribute 'publications_config'`.

- [ ] **Step 3: Implement the config resolvers**

Append to `app/instance_config.py` after `distribution_object_store_config`:

```python
_DEFAULT_PUBLICATIONS_OBJECT_STORE_PREFIX = "agnes/publications"

_PUBLICATIONS_LIMIT_DEFAULTS: dict[str, int] = {
    "max_html_bytes": 31457280,
    "max_versions_per_day": 200,
    "max_comments_per_hour": 100,
    "max_live_versions": 50,
    "max_proposed_versions": 50,
    "max_concurrent_streams": 32,
    "max_exports_per_hour": 20,
    "max_invitations_per_publication": 20,
    "diff_max_bytes": 2097152,
}

_PUBLICATIONS_DS_LIMIT_DEFAULTS: dict = {
    "max_bundle_bytes": 2097152, "max_per_owner": 20, "max_versions": 50,
    "max_versions_per_day": 20, "max_tokens": 5000, "max_token_depth": 16,
    "max_alias_depth": 32, "max_components": 100, "max_component_bytes": 65536,
    "max_guidance_bytes": 262144, "max_palette": 12, "max_description_chars": 500,
    "max_font_links": 4, "font_hosts": ["fonts.googleapis.com"],
}


def publications_config() -> dict:
    """``publications:`` block — the Publications feature (spec 2026-09-15).

    ``enabled`` is the switch ``publications``; ``host`` is the dedicated
    reader hostname (REQUIRED when enabled, see ``validate_publications``).
    """
    raw = dict(get_value("publications", default={}) or {})
    cfg = {
        "enabled": bool(raw.get("enabled", False)),
        "host": str(raw.get("host") or "").strip().lower().rstrip("."),
        "external_access": str(raw.get("external_access") or "allow"),
        "default_visibility": str(raw.get("default_visibility") or "instance"),
        "reader_menu_default": bool(raw.get("reader_menu_default", True)),
        "upload_grace_seconds": int(raw.get("upload_grace_seconds") or 900),
        "invitation_ttl_days": int(raw.get("invitation_ttl_days") or 90),
    }
    env_enabled = os.environ.get("AGNES_PUBLICATIONS_ENABLED")
    if env_enabled is not None:
        cfg["enabled"] = coerce_flag_value(env_enabled, default=False)
    env_host = os.environ.get("AGNES_PUBLICATIONS_HOST")
    if env_host is not None:
        cfg["host"] = env_host.strip().lower().rstrip(".")
    env_ext = os.environ.get("AGNES_PUBLICATIONS_EXTERNAL_ACCESS")
    if env_ext in ("allow", "deny"):
        cfg["external_access"] = env_ext
    if cfg["external_access"] not in ("allow", "deny"):
        cfg["external_access"] = "allow"
    if cfg["default_visibility"] not in ("instance", "public"):
        cfg["default_visibility"] = "instance"
    return cfg


def publications_object_store_config() -> Optional[dict]:
    """Resolved bucket config for publication blobs, or ``None`` when no
    bucket is configured. Same shape and ``*_env`` indirection as
    ``distribution_object_store_config``; a separate namespace so the
    publication bucket can differ from the parquet-distribution one."""
    def _v(name: str, default=None):
        return os.environ.get(f"AGNES_PUBLICATIONS_OBJECT_STORE_{name.upper()}") or get_value(
            "publications", "object_store", name, default=default
        )

    bucket = (_v("bucket") or "").strip()
    if not bucket:
        return None
    access_key_env = _v("access_key_env")
    secret_key_env = _v("secret_key_env")
    return {
        "bucket": bucket,
        "endpoint_url": (_v("endpoint_url") or "").strip() or None,
        "prefix": (_v("prefix", _DEFAULT_PUBLICATIONS_OBJECT_STORE_PREFIX) or "").strip()
        or _DEFAULT_PUBLICATIONS_OBJECT_STORE_PREFIX,
        "region": (_v("region") or "").strip() or None,
        "access_key": os.environ.get(access_key_env) if access_key_env else None,
        "secret_key": os.environ.get(secret_key_env) if secret_key_env else None,
    }


def publications_limits() -> dict:
    raw = dict(get_value("publications", "limits", default={}) or {})
    out: dict = {k: int(raw.get(k, d)) for k, d in _PUBLICATIONS_LIMIT_DEFAULTS.items()}
    ds_raw = dict(get_value("publications", "design_systems", default={}) or {})
    out["design_systems"] = {
        k: (list(ds_raw.get(k, d)) if isinstance(d, list) else int(ds_raw.get(k, d)))
        for k, d in _PUBLICATIONS_DS_LIMIT_DEFAULTS.items()
    }
    return out
```

- [ ] **Step 4: Run config tests**

Run: `.venv/bin/python -m pytest tests/test_publications_config.py -q`
Expected: 5 passed.

- [ ] **Step 5: Add the switch, the flags doc row and the yaml example**

`app/switches.py`, after the `data_apps_allow_same_origin` entry:

```python
    Switch(
        name="publications",
        config_keys=("publications", "enabled"),
        env_var="AGNES_PUBLICATIONS_ENABLED",
        kind="bool",
        default=False,
        effect="restart",
        category="product",
        editable=False,
        lock_reason=(
            "Publications need a dedicated reader host (`publications.host`, a DNS name "
            "under the instance's wildcard) and an object-store bucket "
            "(`publications.object_store.bucket`); flipping the flag without them fails "
            "startup. Configure both in instance.yaml and restart."
        ),
        description=(
            "Publications: self-contained HTML/Markdown documents published at a stable "
            "link on a dedicated host, with versions, proposals, inline comments, guests "
            "and design systems. Off by default."
        ),
    ),
```

`docs/feature-flags.md`, after the `data_apps_allow_same_origin` row:

```
| `publications` | `publications.enabled` | `AGNES_PUBLICATIONS_ENABLED` | `false` | no — needs `publications.host` + `publications.object_store.bucket`, restart | Publications feature (spec 2026-09-15). |
```

`config/instance.yaml.example`, after the `distribution:` block:

```yaml
# --- Publications (optional, off by default) ---------------------------------
#
# Self-contained HTML/Markdown documents published at a stable link on a
# DEDICATED host (`publications.host`), with versions, proposals, inline
# comments, guest invitations, passwords and design systems. Blobs live in
# an S3-compatible bucket (GCS through its S3-interop endpoint works);
# metadata in Postgres (PG-only feature). Both `host` and
# `object_store.bucket` are REQUIRED when `enabled: true` — the server
# refuses to start otherwise. Full reference: docs/publications.md.
#
# publications:
#   enabled: false                    # env AGNES_PUBLICATIONS_ENABLED
#   host: hub.agnes.example.com       # env AGNES_PUBLICATIONS_HOST; a name under your wildcard DNS + TLS
#   external_access: allow            # allow | deny — public links AND guest invitations together
#   default_visibility: instance      # instance | public
#   reader_menu_default: true
#   upload_grace_seconds: 900
#   invitation_ttl_days: 90
#   object_store:
#     bucket: my-agnes-publications
#     prefix: agnes/publications
#     endpoint_url: https://storage.googleapis.com   # GCS S3-interop; unset for AWS S3
#     region: auto
#     access_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY
#     secret_key_env: AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY
#   limits:
#     max_html_bytes: 31457280
#     max_versions_per_day: 200
#     max_comments_per_hour: 100
#     max_live_versions: 50
#     max_proposed_versions: 50
#     max_concurrent_streams: 32
#     max_exports_per_hour: 20
#     max_invitations_per_publication: 20
#     diff_max_bytes: 2097152
#   design_systems:
#     max_bundle_bytes: 2097152
#     max_per_owner: 20
#     max_versions: 50
#     max_versions_per_day: 20
#     max_tokens: 5000
#     max_token_depth: 16
#     max_alias_depth: 32
#     max_components: 100
#     max_component_bytes: 65536
#     max_guidance_bytes: 262144
#     max_palette: 12
#     max_description_chars: 500
#     max_font_links: 4
#     font_hosts: [fonts.googleapis.com]
```

Add to `tests/test_switches.py`:

```python
def test_publications_switch_is_locked_and_restart_effect():
    s = get_switch("publications")
    assert s.config_keys == ("publications", "enabled")
    assert s.env_var == "AGNES_PUBLICATIONS_ENABLED"
    assert s.default is False and s.kind == "bool" and s.effect == "restart"
    assert s.editable is False and "publications.host" in s.lock_reason
```

Run: `.venv/bin/python -m pytest tests/test_switches.py -q` → all pass.

- [ ] **Step 6: Extend the object-store protocol**

`src/object_store.py` — add to `ObjectStore(Protocol)`:

```python
    def list_keys(self, prefix: str) -> Iterator[str]:
        """Yield every key under *prefix* (paginated). Used by the
        publications reconcile job; the distribution mirror keeps its own
        marker index and does not call this."""
        ...

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        """Stream the object at *key* in *chunk_size* pieces without holding
        it in memory. Raises ``KeyError(key)`` when the object is absent."""
        ...
```

Implement on `S3ObjectStore`:

```python
    def list_keys(self, prefix: str) -> Iterator[str]:
        full = _normalize_key(self._prefix, prefix)
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=full):
            for obj in page.get("Contents", []) or []:
                key = obj["Key"]
                yield key[len(self._prefix) + 1 :] if self._prefix and key.startswith(self._prefix + "/") else key

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        try:
            resp = self._client.get_object(Bucket=self._bucket, Key=_normalize_key(self._prefix, key))
        except Exception as exc:  # botocore ClientError
            if _is_not_found(exc):
                raise KeyError(key) from exc
            raise
        body = resp["Body"]
        for chunk in body.iter_chunks(chunk_size):
            if chunk:
                yield chunk
```

Add to `tests/test_object_store.py`:

```python
def test_list_keys_strips_prefix(monkeypatch):
    client = _fake_client(monkeypatch)
    paginator = MagicMock()
    paginator.paginate.return_value = [{"Contents": [{"Key": "agnes/publications/publications/p1/v1/index.html"}]}]
    client.get_paginator.return_value = paginator
    store = S3ObjectStore(bucket="b", prefix="agnes/publications")
    assert list(store.list_keys("publications/p1/")) == ["publications/p1/v1/index.html"]
    paginator.paginate.assert_called_once_with(Bucket="b", Prefix="agnes/publications/publications/p1/")


def test_iter_bytes_streams_chunks(monkeypatch):
    client = _fake_client(monkeypatch)
    body = MagicMock()
    body.iter_chunks.return_value = [b"ab", b"", b"c"]
    client.get_object.return_value = {"Body": body}
    store = S3ObjectStore(bucket="b", prefix="")
    assert list(store.iter_bytes("k", chunk_size=2)) == [b"ab", b"c"]
```

Run: `.venv/bin/python -m pytest tests/test_object_store.py -q` → all pass.

- [ ] **Step 7: Publications store factory and startup guard**

`src/publications/__init__.py`:

```python
"""Publications — self-contained HTML/Markdown documents published at a
stable link (spec docs/superpowers/specs/2026-09-15-publications-design.md,
product decisions #2502). Storage-independent logic lives in this package;
persistence is in src/repositories/publications_pg.py and friends."""
```

`src/publications/store.py`:

```python
"""The object store that holds publication blobs — mandatory, never a
silent no-op (unlike the optional distribution mirror)."""

from __future__ import annotations

import threading
from typing import Optional

from src.object_store import ObjectStore, S3ObjectStore, boto3


class PublicationsStoreUnavailable(RuntimeError):
    """Raised when the publications bucket is not configured or boto3 is missing."""


_lock = threading.Lock()
_cache: Optional[ObjectStore] = None
_ready = False


def publications_object_store() -> ObjectStore:
    global _cache, _ready
    if _ready and _cache is not None:
        return _cache
    with _lock:
        if not _ready:
            from app.instance_config import publications_object_store_config

            cfg = publications_object_store_config()
            if cfg is None:
                raise PublicationsStoreUnavailable("publications.object_store.bucket is not configured")
            if boto3 is None:
                raise PublicationsStoreUnavailable("boto3 is not installed; pip install 'agnes[distribution]'")
            _cache = S3ObjectStore(
                bucket=cfg["bucket"], prefix=cfg.get("prefix") or "", endpoint_url=cfg.get("endpoint_url"),
                region=cfg.get("region"), access_key=cfg.get("access_key"), secret_key=cfg.get("secret_key"),
            )
            _ready = True
    assert _cache is not None
    return _cache


def reset_publications_object_store_cache() -> None:
    global _cache, _ready
    with _lock:
        _cache, _ready = None, False
```

`app/startup_guards.py`:

```python
def validate_publications() -> None:
    """Refuse to boot with `publications.enabled` but no host, no bucket, no
    boto3 or a DuckDB app-state backend — the feature is PG-only and has no
    same-origin or local-disk fallback by design (spec §17)."""
    from app.instance_config import publications_config, publications_object_store_config

    cfg = publications_config()
    if not cfg["enabled"]:
        return
    problems: list[str] = []
    if not cfg["host"]:
        problems.append("publications.host must be set (a DNS name under the instance wildcard)")
    if publications_object_store_config() is None:
        problems.append("publications.object_store.bucket must be set")
    from src.object_store import boto3

    if boto3 is None:
        problems.append("boto3 is not installed (pip install 'agnes[distribution]')")
    if not _use_pg():
        problems.append("app-state backend must be Postgres (publications is a PG-only feature)")
    if problems:
        raise DeploymentConfigError("publications_misconfigured:\n  - " + "\n  - ".join(problems) + "\nSee docs/publications.md.")
```

`app/main.py` inside `lifespan`, right after `validate_deployment()`:

```python
    from app.startup_guards import validate_publications

    validate_publications()
```

`tests/test_startup_guards_publications.py`:

```python
import pytest

from app import startup_guards as sg


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": False, "host": ""})
    sg.validate_publications()


def test_enabled_without_host_and_bucket_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": ""})
    monkeypatch.setattr("app.instance_config.publications_object_store_config", lambda: None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_publications()
    msg = str(exc.value)
    assert "publications_misconfigured" in msg and "publications.host" in msg and "bucket" in msg
```

Run: `.venv/bin/python -m pytest tests/test_startup_guards_publications.py tests/test_publications_config.py -q` → pass.

- [ ] **Step 8: Commit**

```bash
git add app/instance_config.py app/switches.py docs/feature-flags.md config/instance.yaml.example app/startup_guards.py app/main.py src/object_store.py src/publications/__init__.py src/publications/store.py tests/test_publications_config.py tests/test_object_store.py tests/test_switches.py tests/test_startup_guards_publications.py
git commit -m "feat(publications): config, switch, startup guard, object-store list/stream"
```

---

### Task 2: Models, migration `0122_publications`, PG-only repositories

**Files:**
- Create: `src/models/publications.py`, `src/models/design_systems.py`
- Modify: `src/models/__init__.py` (alphabetized import block)
- Create: `migrations/versions/0122_publications.py`
- Modify: `migrations/shipped_revision_ids.txt` (append `0122_publications`)
- Create: `src/repositories/publications_pg.py`, `src/repositories/publication_comments_pg.py`, `src/repositories/design_systems_pg.py`
- Modify: `src/repositories/__init__.py` (`__all__`, `_REGISTRY`, three factories)
- Test: `tests/db_pg/test_publications_pg.py`, `tests/db_pg/test_publication_comments_pg.py`, `tests/db_pg/test_design_systems_pg.py`; existing `tests/db_pg/test_alembic_roundtrip.py::test_no_model_migration_drift` and `tests/test_alembic_revision_ratchet.py` must stay green.

**Interfaces:**
- Consumes: `src.db_pg.Base`, `src.repositories._build`, `pg_engine` fixture.
- Produces:
  - `src.repositories.publications_repo() -> PublicationsPgRepository` with:
    `create(*, owner_user_id, title, visibility, instance_audience, accept_versions_mode, comments_mode, reader_menu, created_by_agent_id=None, created_by_context=None, design_system_ref=None) -> dict` (allocates ids; `next_version=1`, `head_version=None`),
    `get(publication_id) -> dict | None`, `get_by_share_id(share_id) -> dict | None`,
    `list_for_user(user_id, *, group_ids: list[str], status=None, q=None, limit=50) -> list[dict]` (owner OR read grant via `resource_grants`),
    `list_all(*, status=None, limit=200) -> list[dict]`,
    `update_settings(publication_id, **fields) -> dict` (whitelist: title, status, head_mode, head_version, accept_versions_mode, comments_mode, reader_menu, visibility, instance_audience, design_system_ref, password_hash + password_epoch bump, trashed_at, owner_user_id),
    `allocate_version_number(conn, publication_id) -> int` (runs inside a caller-provided transaction: `UPDATE publications SET next_version = next_version + 1 WHERE id=:id RETURNING next_version - 1`),
    `reserve_version(conn, publication_id, number, *, author_user_id, author_agent_id, title, note, base_version, source_type, html_key, source_key, design_system_ref) -> None`,
    `finalize_version(conn, publication_id, number, *, state, html_bytes, source_bytes, html_sha256) -> None`,
    `get_version(publication_id, number) -> dict | None`, `list_versions(publication_id, *, states=("live","proposed")) -> list[dict]`,
    `set_version_state(conn, publication_id, number, state) -> None`, `delete_version(conn, publication_id, number) -> dict` (returns the deleted row for its keys),
    `recompute_head(conn, publication_id) -> int | None`,
    `rotate_share_id(publication_id) -> str`, `delete(publication_id) -> list[str]` (returns object keys of every version, used by the outbox),
    `grants_for(publication_id) -> list[dict]`, `set_grant(publication_id, group_id, level) -> None`, `remove_grant(publication_id, group_id) -> None`, `level_for_groups(publication_id, group_ids) -> str | None`,
    `invitations_for(publication_id) -> list[dict]`, `create_invitation(publication_id, *, name, secret_hash, created_by, expires_at) -> dict`, `revoke_invitation(publication_id, invitation_id) -> bool`, `get_invitation(publication_id, invitation_id) -> dict | None`, `touch_invitation(invitation_id) -> None`,
    `bump_counter(conn, scope, key, bucket) -> int` (`INSERT … ON CONFLICT DO UPDATE SET value = value + 1 RETURNING value`), `read_counter(scope, key, bucket) -> int`,
    `enqueue_blob_deletions(conn, publication_id, keys) -> None`, `pending_blob_deletions(limit=100) -> list[dict]`, `mark_blob_deletion(id, *, done: bool, error: str | None) -> None`,
    `expired_reserved(older_than) -> list[dict]`, `all_referenced_keys() -> set[str]`, `usage() -> dict` (`{"owners": [{owner_user_id, publications, versions, bytes}], "instance": {publications, versions, bytes}}`).
    Engine access for service transactions: `PublicationsPgRepository.engine` property (SQLAlchemy `Engine`), so the service can open `with repo.engine.begin() as conn:` and pass `conn` to the `conn`-taking methods.
  - `src.repositories.publication_comments_repo() -> PublicationCommentsPgRepository` with `create_thread(*, publication_id, version_number, selector: dict, body, author_user_id=None, author_guest_id=None) -> dict`, `get_thread(thread_id) -> dict | None`, `list_threads(publication_id, *, version_number=None) -> list[dict]` (each with `replies: list[dict]`), `add_reply(thread_id, *, body, author_user_id=None, author_guest_id=None) -> dict`, `set_resolved(thread_id, *, resolved: bool, by: str | None) -> dict`, `delete_thread(thread_id) -> bool`, `count_threads_referencing(publication_id, version_number, *, open_only=True) -> int`, `thread_bytes(thread_id) -> int`.
  - `src.repositories.design_systems_repo() -> DesignSystemsPgRepository` with `create(*, slug, name, description, owner_user_id, forked_from=None) -> dict`, `get(ref) -> dict | None` (id or slug), `list(*, owner_user_id=None, limit=200) -> list[dict]`, `update_meta(ds_id, *, name=None, description=None) -> dict`, `allocate_version_number(conn, ds_id) -> int`, `add_version(conn, ds_id, number, *, bundle_key, bundle_sha256, bundle_bytes, author_user_id) -> dict`, `list_versions(ds_id) -> list[dict]`, `get_version(ds_id, number) -> dict | None`, `delete_version(ds_id, number) -> dict`, `delete(ds_id) -> list[str]` (keys), `count_for_owner(owner_user_id) -> int`.
  - Row dict keys match the column names in the models below; timestamps are `datetime`.

- [ ] **Step 1: Write the models**

`src/models/publications.py`:

```python
"""SQLAlchemy models behind Publications (PG-ONLY, A3 ratchet — no src/db.py step).

Spec: docs/superpowers/specs/2026-09-15-publications-design.md §5.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PUBLICATION_VISIBILITIES: tuple[str, ...] = ("instance", "public")
PUBLICATION_AUDIENCES: tuple[str, ...] = ("everyone", "shared")
PUBLICATION_STATUSES: tuple[str, ...] = ("draft", "final", "trashed")
HEAD_MODES: tuple[str, ...] = ("latest", "pinned")
ACCEPT_VERSIONS_MODES: tuple[str, ...] = ("off", "anyone", "shared")
COMMENTS_MODES: tuple[str, ...] = ("anyone", "shared", "off")
VERSION_STATES: tuple[str, ...] = ("reserved", "live", "proposed")
GRANT_LEVELS: tuple[str, ...] = ("contribute", "manage")
SOURCE_TYPES: tuple[str, ...] = ("html", "markdown")


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    share_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    created_by_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'instance'"))
    instance_audience: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'shared'"))
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'draft'"))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    head_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'latest'"))
    head_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    accept_versions_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'off'"))
    comments_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'anyone'"))
    reader_menu: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        Index("ix_publications_owner", "owner_user_id"),
        Index("ix_publications_status", "status"),
    )


class PublicationVersion(Base):
    __tablename__ = "publication_versions"

    publication_id: Mapped[str] = mapped_column(String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    html_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    source_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    html_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_publication_versions_state", "publication_id", "state"),)


class PublicationGrant(Base):
    __tablename__ = "publication_grants"

    publication_id: Mapped[str] = mapped_column(String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[str] = mapped_column(String, ForeignKey("user_groups.id", ondelete="CASCADE"), primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))


class PublicationCommentThread(Base):
    __tablename__ = "publication_comment_threads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    selector: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (Index("ix_pub_comment_threads_pub_version", "publication_id", "version_number"),)


class PublicationCommentReply(Base):
    __tablename__ = "publication_comment_replies"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, ForeignKey("publication_comment_threads.id", ondelete="CASCADE"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (Index("ix_pub_comment_replies_thread", "thread_id"),)


class PublicationInvitation(Base):
    __tablename__ = "publication_invitations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    secret_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (Index("ix_pub_invitations_pub", "publication_id"),)


class PublicationCounter(Base):
    __tablename__ = "publication_counters"

    scope: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    bucket: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class PublicationBlobDeletion(Base):
    __tablename__ = "publication_blob_deletions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    publication_id: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_pub_blob_deletions_pending", "done_at"),)
```

`src/models/design_systems.py`:

```python
"""Design systems (Publications) — PG-ONLY (A3). Spec §12."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DesignSystem(Base):
    __tablename__ = "design_systems"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    forked_from: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    next_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    head_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (Index("ix_design_systems_owner", "owner_user_id"),)


class DesignSystemVersion(Base):
    __tablename__ = "design_system_versions"

    design_system_id: Mapped[str] = mapped_column(String, ForeignKey("design_systems.id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    bundle_sha256: Mapped[str] = mapped_column(String, nullable=False)
    bundle_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_user_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))
```

Add both modules to the alphabetized import block in `src/models/__init__.py`.

- [ ] **Step 2: Write the migration**

`migrations/versions/0122_publications.py` — header `revision = "0122_publications"`, `down_revision = "0121_agent_runs"`; `upgrade()` guards on `"publications" in insp.get_table_names()` and creates the ten tables above with `op.create_table` mirroring every column, nullability, `server_default` and index EXACTLY (the roundtrip drift test compares them); FKs: `publications.owner_user_id → users.id`, `publication_versions.publication_id → publications.id ondelete CASCADE`, `publication_grants.{publication_id → publications.id CASCADE, group_id → user_groups.id CASCADE}`, `publication_comment_threads.publication_id → publications.id CASCADE`, `publication_comment_replies.thread_id → publication_comment_threads.id CASCADE`, `publication_invitations.publication_id → publications.id CASCADE`, `design_systems.owner_user_id → users.id`, `design_system_versions.design_system_id → design_systems.id CASCADE`. `downgrade()` drops in reverse dependency order, each guarded. Append `0122_publications` to `migrations/shipped_revision_ids.txt`.

Run: `.venv/bin/python -m pytest tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_roundtrip.py -q` → pass (the roundtrip test needs the `pg_engine` fixture's Postgres; skip-marked without it).

- [ ] **Step 3: Write the failing repository contract test**

`tests/db_pg/test_publications_pg.py`:

```python
import pytest

from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper


@pytest.fixture
def repos(pg_engine):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")
    from src.repositories.publications_pg import PublicationsPgRepository

    import sqlalchemy as sa
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, role, created_at) VALUES ('u1','a@example.com','user',now()) ON CONFLICT DO NOTHING"))
    return PublicationsPgRepository(pg_engine)


def test_create_allocates_ids_and_first_number(repos):
    row = repos.create(owner_user_id="u1", title="Q3", visibility="instance", instance_audience="shared",
                       accept_versions_mode="off", comments_mode="anyone", reader_menu=True)
    assert len(row["id"]) >= 20 and row["share_id"] == row["id"] and row["next_version"] == 1
    with repos.engine.begin() as conn:
        n1 = repos.allocate_version_number(conn, row["id"])
        n2 = repos.allocate_version_number(conn, row["id"])
    assert (n1, n2) == (1, 2)


def test_reserve_finalize_and_head(repos):
    row = repos.create(owner_user_id="u1", title="T", visibility="public", instance_audience="everyone",
                       accept_versions_mode="anyone", comments_mode="anyone", reader_menu=True)
    with repos.engine.begin() as conn:
        n = repos.allocate_version_number(conn, row["id"])
        repos.reserve_version(conn, row["id"], n, author_user_id="u1", author_agent_id=None, title="T", note=None,
                              base_version=None, source_type="html", html_key=f"publications/{row['id']}/v{n}/index.html",
                              source_key=None, design_system_ref=None)
    assert repos.get_version(row["id"], n)["state"] == "reserved"
    with repos.engine.begin() as conn:
        repos.finalize_version(conn, row["id"], n, state="live", html_bytes=10, source_bytes=0, html_sha256="x")
        assert repos.recompute_head(conn, row["id"]) == n
    assert repos.get(row["id"])["head_version"] == n


def test_counter_is_atomic_and_bucketed(repos):
    with repos.engine.begin() as conn:
        assert repos.bump_counter(conn, "versions", "p1:u1", "2026-09-15") == 1
        assert repos.bump_counter(conn, "versions", "p1:u1", "2026-09-15") == 2
    assert repos.read_counter("versions", "p1:u1", "2026-09-16") == 0


def test_delete_returns_keys_and_cascades(repos):
    row = repos.create(owner_user_id="u1", title="T", visibility="public", instance_audience="everyone",
                       accept_versions_mode="off", comments_mode="off", reader_menu=False)
    with repos.engine.begin() as conn:
        n = repos.allocate_version_number(conn, row["id"])
        repos.reserve_version(conn, row["id"], n, author_user_id="u1", author_agent_id=None, title="T", note=None,
                              base_version=None, source_type="markdown", html_key="k/index.html", source_key="k/source.md", design_system_ref=None)
    keys = repos.delete(row["id"])
    assert sorted(keys) == ["k/index.html", "k/source.md"] and repos.get(row["id"]) is None
```

Run: `.venv/bin/python -m pytest tests/db_pg/test_publications_pg.py -q` → FAIL (`ModuleNotFoundError: src.repositories.publications_pg`).

- [ ] **Step 4: Implement the three repositories**

`src/repositories/publications_pg.py` — class skeleton and the two methods the service's transactions rely on; implement every method in the Interfaces list with the same `sa.text` + `:named` bind style as `issue_reports_pg.py`:

```python
"""Publications metadata — POSTGRES-ONLY repository (A3 ratchet)."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Iterable, Optional
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_PUB_COLS = (
    "id, share_id, owner_user_id, created_by_agent_id, created_by_context, title, visibility, instance_audience, "
    "password_hash, password_epoch, status, trashed_at, head_mode, head_version, next_version, accept_versions_mode, "
    "comments_mode, reader_menu, design_system_ref, created_at, updated_at"
)
_SETTINGS_WHITELIST = frozenset({
    "title", "status", "head_mode", "head_version", "accept_versions_mode", "comments_mode", "reader_menu",
    "visibility", "instance_audience", "design_system_ref", "password_hash", "trashed_at", "owner_user_id",
})


def _row(m) -> dict[str, Any]:
    return dict(m) if m is not None else None


class PublicationsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(self, *, owner_user_id: str, title: str, visibility: str, instance_audience: str,
               accept_versions_mode: str, comments_mode: str, reader_menu: bool,
               created_by_agent_id: str | None = None, created_by_context: dict | None = None,
               design_system_ref: str | None = None) -> dict[str, Any]:
        pub_id = secrets.token_urlsafe(18)
        with self._engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO publications (id, share_id, owner_user_id, created_by_agent_id, created_by_context, title, "
                "visibility, instance_audience, accept_versions_mode, comments_mode, reader_menu, design_system_ref) "
                "VALUES (:id, :id, :owner, :agent, CAST(:ctx AS jsonb), :title, :vis, :aud, :avm, :cm, :rm, :ds)"),
                {"id": pub_id, "owner": owner_user_id, "agent": created_by_agent_id,
                 "ctx": _json(created_by_context), "title": title, "vis": visibility, "aud": instance_audience,
                 "avm": accept_versions_mode, "cm": comments_mode, "rm": reader_menu, "ds": design_system_ref})
        return self.get(pub_id)  # type: ignore[return-value]

    def allocate_version_number(self, conn: Connection, publication_id: str) -> int:
        n = conn.execute(sa.text(
            "UPDATE publications SET next_version = next_version + 1, updated_at = current_timestamp "
            "WHERE id = :id RETURNING next_version - 1"), {"id": publication_id}).scalar_one()
        return int(n)

    def recompute_head(self, conn: Connection, publication_id: str) -> Optional[int]:
        pub = conn.execute(sa.text("SELECT head_mode, head_version FROM publications WHERE id = :id FOR UPDATE"),
                           {"id": publication_id}).mappings().one()
        if pub["head_mode"] == "pinned" and pub["head_version"] is not None:
            live = conn.execute(sa.text(
                "SELECT 1 FROM publication_versions WHERE publication_id = :id AND number = :n AND state = 'live'"),
                {"id": publication_id, "n": pub["head_version"]}).first()
            if live:
                return int(pub["head_version"])
        latest = conn.execute(sa.text(
            "SELECT max(number) FROM publication_versions WHERE publication_id = :id AND state = 'live'"),
            {"id": publication_id}).scalar()
        conn.execute(sa.text(
            "UPDATE publications SET head_version = :h, head_mode = CASE WHEN :h IS NULL THEN 'latest' ELSE head_mode END, "
            "updated_at = current_timestamp WHERE id = :id"), {"h": latest, "id": publication_id})
        return int(latest) if latest is not None else None

    def bump_counter(self, conn: Connection, scope: str, key: str, bucket: str) -> int:
        return int(conn.execute(sa.text(
            "INSERT INTO publication_counters (scope, key, bucket, value) VALUES (:s, :k, :b, 1) "
            "ON CONFLICT (scope, key, bucket) DO UPDATE SET value = publication_counters.value + 1 RETURNING value"),
            {"s": scope, "k": key, "b": bucket}).scalar_one())
```

(`_json` = `json.dumps` or `None`; every other method follows the same shape. `list_for_user` joins `resource_grants` on `resource_type='publication'` with `group_id = ANY(:groups)` or `scope='everyone'`, unioned with `owner_user_id = :uid`. `usage()` is `SELECT owner_user_id, count(distinct publication_id), count(*), sum(html_bytes + source_bytes)` grouped, plus totals.)

`src/repositories/publication_comments_pg.py` and `src/repositories/design_systems_pg.py`: same style; thread rows returned with `replies` embedded (one query per thread list: `SELECT … FROM publication_comment_replies WHERE thread_id = ANY(:ids) ORDER BY created_at`).

Register in `src/repositories/__init__.py`:

```python
    "publications": {PG: ("src.repositories.publications_pg", "PublicationsPgRepository")},
    "publication_comments": {PG: ("src.repositories.publication_comments_pg", "PublicationCommentsPgRepository")},
    "design_systems": {PG: ("src.repositories.design_systems_pg", "DesignSystemsPgRepository")},
```

```python
def publications_repo() -> Any:
    """Publications metadata (PG-only)."""
    return _build("publications")


def publication_comments_repo() -> Any:
    """Publication comment threads + replies (PG-only)."""
    return _build("publication_comments")


def design_systems_repo() -> Any:
    """Design systems + versions (PG-only)."""
    return _build("design_systems")
```

and the three names in `__all__`.

- [ ] **Step 5: Run the contract tests and the ratchets**

Run: `.venv/bin/python -m pytest tests/db_pg/test_publications_pg.py tests/db_pg/test_publication_comments_pg.py tests/db_pg/test_design_systems_pg.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py -q`
Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add src/models/publications.py src/models/design_systems.py src/models/__init__.py migrations/versions/0122_publications.py migrations/shipped_revision_ids.txt src/repositories/publications_pg.py src/repositories/publication_comments_pg.py src/repositories/design_systems_pg.py src/repositories/__init__.py tests/db_pg/test_publications_pg.py tests/db_pg/test_publication_comments_pg.py tests/db_pg/test_design_systems_pg.py
git commit -m "feat(publications): models, migration 0122, PG-only repositories"
```

---

### Task 3: Resource types, sharing levels, access helpers, audit catalog

**Files:**
- Modify: `app/resource_types.py:36-61` (enum: `PUBLICATION = "publication"`, `DESIGN_SYSTEM = "design_system"`), `:1189` (two `ResourceTypeSpec` entries + `_publication_blocks`, `_design_system_blocks`).
- Modify: `app/services/library_sharing.py:123-159` (owner resolvers `_publication_owner`, `_design_system_owner`; `SHAREABLE_TYPES` labels `"publication"`, `"design system"`).
- Create: `app/publications/__init__.py`, `app/publications/access.py`.
- Modify: `src/audit_events.py` (CATALOG entries listed below; add `"publication."` and `"design_system."` to `DYNAMIC_ACTION_PREFIXES` is NOT done — every action is explicit).
- Test: `tests/test_publications_access.py`, existing `tests/test_resource_types.py`-style guards (`scripts/verify_syncmap.py`), `tests/test_audit_catalog.py`.

**Interfaces:**
- Consumes: `publications_repo()`, `app.auth.access.is_user_admin(user_id)`, `src.repositories.user_groups_repo().group_ids_for_user(user_id)` (existing), `app.auth.session_principal.PRINCIPAL_TYPES`.
- Produces:
  - `app.publications.access.LEVEL_ORDER = ("read", "contribute", "manage", "owner", "admin")`.
  - `app.publications.access.human_id(user) -> str` (a plain dict → `user["id"]`; `AgentPrincipal` → `caller_user_id or owner_user_id`; `DataAppViewerPrincipal` → `viewer_user_id`; `SessionPrincipal` → the first of `participant_user_ids`; never Admin).
  - `app.publications.access.effective_level(user, publication: dict) -> str | None` — `"admin"` for Admin (plain dict with `is_admin`), `"owner"` when `publication["owner_user_id"] == human_id(user)`, else max of `publication_grants.level_for_groups` and `"read"` when a `resource_grants(publication, id)` row (or `scope='everyone'`) matches the user's groups, else `"read"` when `visibility == "instance" and instance_audience == "everyone"`, else `None`.
  - `app.publications.access.at_least(level: str | None, required: str) -> bool`.
  - `app.publications.access.require_publication_level(required: str)` — FastAPI dependency factory: resolves `get_current_user`, loads the publication by `{publication_id}` path param, computes `effective_level`, raises `404 publication_not_found` when `None`, `403 insufficient_level` otherwise; returns `(user, publication_row, level)`.
  - `app.publications.access.may_submit_version(level, publication) -> "live" | "proposed" | None` and `may_comment(level, publication, *, is_guest: bool) -> bool` encoding spec §7.
  - Audit actions in `src/audit_events.py::CATALOG` (category `"mutation"` unless noted): `publication.create`, `publication.version.submit`, `publication.version.promote`, `publication.version.reject`, `publication.version.delete`, `publication.head.pin`, `publication.settings.update`, `publication.visibility.update`, `publication.password.set`, `publication.password.clear`, `publication.link.rotate`, `publication.trash`, `publication.restore`, `publication.purge`, `publication.comment.create`, `publication.comment.reply`, `publication.comment.resolve`, `publication.comment.delete`, `publication.invitation.create`, `publication.invitation.revoke`, `publication.share.update`, `publication.ownership.transfer`, `publication.viewer_session` (category `"auth"`), `publication.read` (category `"read"`), `publication.usage` (category `"read"`), `publication.gc` (category `"system"`), `design_system.create`, `design_system.version`, `design_system.fork`, `design_system.update`, `design_system.delete`.

- [ ] **Step 1: Failing access tests**

`tests/test_publications_access.py`:

```python
from app.publications import access


def _pub(**kw):
    base = {"id": "p1", "owner_user_id": "owner", "visibility": "instance", "instance_audience": "shared",
            "accept_versions_mode": "off", "comments_mode": "anyone", "status": "draft"}
    base.update(kw)
    return base


def test_owner_and_admin_levels(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    assert access.effective_level({"id": "owner"}, _pub()) == "owner"
    assert access.effective_level({"id": "x", "is_admin": True}, _pub()) == "admin"
    assert access.effective_level({"id": "x"}, _pub()) is None
    assert access.effective_level({"id": "x"}, _pub(instance_audience="everyone")) == "read"


def test_grant_levels_dominate_read(monkeypatch):
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")
    assert access.effective_level({"id": "x"}, _pub()) == "manage"


def test_submit_and_comment_matrix():
    assert access.may_submit_version("owner", _pub()) == "live"
    assert access.may_submit_version("manage", _pub()) == "live"
    assert access.may_submit_version("read", _pub(accept_versions_mode="anyone")) == "proposed"
    assert access.may_submit_version("read", _pub(accept_versions_mode="shared")) is None
    assert access.may_submit_version("contribute", _pub(accept_versions_mode="shared")) == "proposed"
    assert access.may_submit_version("contribute", _pub(accept_versions_mode="off")) is None
    assert access.may_comment("read", _pub(comments_mode="shared"), is_guest=False) is False
    assert access.may_comment(None, _pub(comments_mode="off"), is_guest=True) is True
```

Run → FAIL (`ModuleNotFoundError`).

- [ ] **Step 2: Implement `app/publications/access.py`**

```python
"""Who may do what to a publication — spec §7 in one place."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Depends, HTTPException, Request

from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES

LEVEL_ORDER: tuple[str, ...] = ("read", "contribute", "manage", "owner", "admin")


def _rank(level: Optional[str]) -> int:
    return LEVEL_ORDER.index(level) if level in LEVEL_ORDER else -1


def at_least(level: Optional[str], required: str) -> bool:
    return _rank(level) >= _rank(required)


def human_id(user: Any) -> str:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    if isinstance(user, AgentPrincipal):
        return str(user.caller_user_id or user.owner_user_id)
    if isinstance(user, DataAppViewerPrincipal):
        return str(user.viewer_user_id)
    if isinstance(user, SessionPrincipal):
        return str(user.participant_user_ids[0])
    return str(user["id"])


def _is_admin(user: Any) -> bool:
    return (not isinstance(user, PRINCIPAL_TYPES)) and bool(user.get("is_admin"))


def _group_ids(user_id: str) -> list[str]:
    from app.auth.access import _user_group_ids

    return sorted(_user_group_ids(user_id))


def _read_grant_matches(publication_id: str, group_ids: list[str]) -> bool:
    from src.repositories import resource_grants_repo

    return resource_grants_repo().has_grant(group_ids, "publication", publication_id, include_everyone=True)


def _level_for_groups(publication_id: str, group_ids: list[str]) -> Optional[str]:
    from src.repositories import publications_repo

    return publications_repo().level_for_groups(publication_id, group_ids)


def effective_level(user: Any, publication: dict) -> Optional[str]:
    if _is_admin(user):
        return "admin"
    uid = human_id(user)
    if publication["owner_user_id"] == uid:
        return "owner"
    groups = _group_ids(uid)
    granted = _level_for_groups(publication["id"], groups)
    if granted:
        return granted
    if _read_grant_matches(publication["id"], groups):
        return "read"
    if publication["visibility"] == "instance" and publication["instance_audience"] == "everyone":
        return "read"
    return None


def may_submit_version(level: Optional[str], publication: dict) -> Optional[str]:
    if at_least(level, "manage"):
        return "live"
    mode = publication["accept_versions_mode"]
    if mode == "anyone" and level is not None:
        return "proposed"
    if mode == "shared" and at_least(level, "contribute"):
        return "proposed"
    return None


def may_comment(level: Optional[str], publication: dict, *, is_guest: bool) -> bool:
    if is_guest:
        return True  # the invitation itself is the grant (spec §8.3)
    if at_least(level, "manage"):
        return True
    mode = publication["comments_mode"]
    if mode == "anyone":
        return level is not None
    if mode == "shared":
        return at_least(level, "contribute")
    return False


def require_publication_level(required: str):
    """Dependency factory: ``(user, publication, level)`` or 404/403.

    404 (never 403) when the caller cannot see the publication at all — the
    same existence non-leak rule as ``app/api/sharing.py``."""

    def _dep(request: Request, user: Any = Depends(get_current_user)):
        from src.repositories import publications_repo

        pub = publications_repo().get(request.path_params["publication_id"])
        level = effective_level(user, pub) if pub else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "publication_not_found"})
        if not at_least(level, required):
            raise HTTPException(status_code=403, detail={"error": "insufficient_level", "required": required})
        return user, pub, level

    _dep.__qualname__ = f"require_publication_level.<locals>._dep[{required}]"
    return _dep
```

(`has_grant(group_ids, resource_type, resource_id, include_everyone=True)` is `src/repositories/resource_grants_pg.py:227`; `_user_group_ids(user_id)` is `app/auth/access.py:116`. Keep the two private wrappers so the tests can monkeypatch them.)

Add `tests/test_route_auth_guard.py` recognition: extend `recognized_calls` qualname check with the prefix `require_publication_level.<locals>` next to the `require_resource_access.<locals>` rule.

- [ ] **Step 3: Resource types and sharing**

`app/resource_types.py`: add enum members and

```python
def _publication_blocks() -> list[Block]:
    from src.repositories import publications_repo

    rows = publications_repo().list_all(limit=_GRANT_PROJECTION_LIMIT)
    rows = [r for r in rows if r.get("status") != "trashed"]
    if not rows:
        return []
    return [{"id": "publications", "name": "Publications", "items": [
        {"resource_id": r["id"], "name": r["title"], "category": "publication",
         "description": f"{r['visibility']} · v{r['head_version'] or 0}"} for r in rows]}]
```

and the spec entries:

```python
    ResourceType.PUBLICATION: ResourceTypeSpec(
        key=ResourceType.PUBLICATION, family=ResourceFamily.KNOWLEDGE, display_name="Publications",
        description="A published HTML/Markdown document with versions and inline comments (read access; contribute/manage levels are set by the owner in Share).",
        id_format="<publication id>", list_blocks=_publication_blocks,
    ),
    ResourceType.DESIGN_SYSTEM: ResourceTypeSpec(
        key=ResourceType.DESIGN_SYSTEM, family=ResourceFamily.KNOWLEDGE, display_name="Design systems",
        description="A versioned design-token bundle publications are authored against.",
        id_format="<ds_id>", list_blocks=_design_system_blocks, offered_on_access=False,
    ),
```

`app/services/library_sharing.py`: `_publication_owner(resource_id)` → `publications_repo().get(resource_id)["owner_user_id"]`, `_design_system_owner` likewise; register both in `_OWNER_RESOLVERS`; `SHAREABLE_TYPES[...] = "publication"` / `"design system"`.

`app/api/sharing.py`: `SetSharesRequest` gains `levels: dict[str, str] | None = None` (group_id → `contribute|manage`), applied only when `resource_type == "publication"` through `publications_repo().set_grant/remove_grant` after `set_shares`; `get_share_state` returns `levels` for publications. Audit: `publication.share.update`.

- [ ] **Step 4: Audit catalog**

`src/audit_events.py::CATALOG` — one `AuditEvent` per action listed in Interfaces, e.g.

```python
    "publication.create": AuditEvent("publication.create", "mutation", "A publication was created (version 1 submitted)."),
    "publication.version.submit": AuditEvent("publication.version.submit", "mutation", "A version was submitted (live or proposed)."),
    "publication.viewer_session": AuditEvent("publication.viewer_session", "auth", "A one-time handoff code was redeemed on the publications host."),
    "publication.read": AuditEvent("publication.read", "read", "A publication's metadata or content was read through the main API."),
    "publication.gc": AuditEvent("publication.gc", "system", "The publications garbage collector ran (outbox drain, reserved expiry, reconcile)."),
```

Run: `.venv/bin/python -m pytest tests/test_publications_access.py tests/test_audit_catalog.py tests/test_route_auth_guard.py -q && .venv/bin/python scripts/verify_syncmap.py` → pass.

- [ ] **Step 5: Commit**

```bash
git add app/resource_types.py app/services/library_sharing.py app/api/sharing.py app/publications/__init__.py app/publications/access.py src/audit_events.py tests/test_publications_access.py tests/test_route_auth_guard.py
git commit -m "feat(publications): resource types, share levels, access helpers, audit catalog"
```

---

### Task 4: Ported pure modules (builder, diff, selectors, export, tokens, designs, designkit) + dependencies

**Files:**
- Modify: `pyproject.toml` `server` extra: add `"mdit-py-plugins>=0.4.0"`, `"linkify-it-py>=2.0.0"`, `"markdownify>=1.2.0"`; run `uv lock`; commit `uv.lock`.
- Create: `src/publications/builder.py`, `src/publications/diff.py`, `src/publications/selectors.py`, `src/publications/export_markdown.py`, `src/publications/tokens.py`, `src/publications/designs.py`, `src/publications/designkit.py`, `src/publications/ids.py`.
- Create: `tests/publications/__init__.py`, `tests/publications/test_builder.py`, `test_diff.py`, `test_selectors.py`, `test_export_markdown.py`, `test_tokens.py`, `test_designs.py`, `test_designkit.py`, `test_example_design_systems.py`.
- Copy: `examples/design-systems/*.json` (10 files) from the Hub to `docs/examples/design-systems/`.

**Interfaces:**
- Consumes: Hub sources at `/Users/padak/github/kbc_ai_artifact/src/{builder,diff,comments,export,tokens,designs,designkit}.py` and their tests.
- Produces:
  - `src.publications.builder.BuiltDocument(html: str, title: str, source_type: str)`; `build_from_html(html, title=None) -> BuiltDocument`; `build_from_markdown(md, title=None, *, static_base: str = "/_static") -> BuiltDocument`; `BuildError`; `DEFAULT_TITLE = "Untitled publication"`. The page template references `{static_base}/highlight.min.js`, `{static_base}/highlight.min.css`, `{static_base}/mermaid.min.js` (UMD build; init with `mermaid.initialize({startOnLoad:true})`), never a CDN.
  - `src.publications.diff.VersionText(number: int, html: str, markdown: str | None)`; `compute_diff(a: VersionText, b: VersionText, fmt: "unified"|"json"|"html", max_bytes: int) -> tuple[str, str]` (body, content_type); `DiffError`.
  - `src.publications.selectors.Selector(exact, prefix="", suffix="")` with `to_dict/from_dict`; `MAX_BODY_CHARS=10_000`, `MAX_QUOTE_CHARS=2_000`, `MAX_REPLIES_PER_THREAD=500`, `MAX_THREAD_BYTES=2_000_000`; `validate_body(body, what) -> None`; `text_of_html(html: str) -> str` (tag-stripped, whitespace-normalised) and `anchor_present(selector: Selector, text: str) -> bool` (`exact` occurs in `text` after the same normalisation; used by the server-side anchor check, spec §8.4).
  - `src.publications.export_markdown.markdown_of_html(html) -> str | None`; `head_source(*, title, html, markdown_source) -> tuple[filename, content_type, body, kind]` with kinds `original|converted|none`; `slugify(text, fallback="")`.
  - `src.publications.tokens`: the Hub module verbatim (`TokenSet`, `TokenLimits`, `validate_document`, `to_css`, `concrete_value`, `variable_name`, `alias_target`, `TokenError`, `TokenValidationError`).
  - `src.publications.designs.DesignLimits` dataclass (the fourteen `design_systems.*` keys) with `from_config(cfg: dict) -> DesignLimits`; `validate_bundle(raw, *, limits: DesignLimits) -> tuple[dict, list[dict]]`; `BundleError`; `SLUG_RE`, `ID_PREFIX`, `ROLE_TYPES`, `CHART_LIBRARIES`, `DIAGRAM_LIBRARIES`; plus the executable-content rule: any component `html`/`css` matching `(?i)<script|on\w+\s*=|javascript:|<iframe|<object|<embed|expression\(` yields finding `{"pointer": "/components/N/html", "code": "component_executable"}` → `BundleError`.
  - `src.publications.designkit`: the Hub module verbatim (`role_css_vars`, `starter_html(bundle, base, dark, *, chartjs_url, mermaid_url)`, `fill_starter`, `style_guide_html(...)`, `is_safe_css_color`, `role_values`).
  - `src.publications.ids.new_id() -> str` (`token_urlsafe(18)`), `new_design_system_id() -> "ds_" + token_urlsafe(18)`, `prefixed(prefix) -> f"{prefix}_{uuid4().hex[:16]}"`.

- [ ] **Step 1: Dependencies**

Edit `pyproject.toml` `server` extra (next to `"markdown-it-py>=3.0"`): add `"mdit-py-plugins>=0.4.0"`, `"linkify-it-py>=2.0.0"`, `"markdownify>=1.2.0"`. Run `uv lock`; then `uv pip install ".[dev,server]"`.

- [ ] **Step 2: Port `builder.py` with its tests first**

Copy `tests/test_builder.py` classes `TestBuildFromHtml`, `TestBuildFromMarkdown` into `tests/publications/test_builder.py`, replacing `src.builder` with `src.publications.builder`, `BuiltArtifact` with `BuiltDocument`, `"Untitled artifact"` with `"Untitled publication"`, and the CDN-pinning tests with:

```python
def test_markdown_page_references_only_local_static():
    doc = build_from_markdown("# Hi\n\n```mermaid\ngraph TD; a-->b\n```")
    assert "cdn.jsdelivr.net" not in doc.html and "/_static/mermaid.min.js" in doc.html
    assert "/_static/highlight.min.js" in doc.html and '<pre class="mermaid">' in doc.html
```

Run → FAIL. Port `src/builder.py` functions `build_from_html`, `build_from_markdown`, `_make_markdown`, `_install_mermaid_fence`, `_render_markdown_body`, `_render_page`, `_clean`, `_strip_tags`, `_title_from_html`, `_front_matter_block`, `_title_from_front_matter`, `_title_from_markdown`, `_linkify_available`, `PAGE_TEMPLATE` into `src/publications/builder.py`; exclude every git function (`build_from_git`, `_clone`, `_validate_git_url`, `_inline_images`, …). Replace the five CDN constants with `{static_base}`-relative paths and drop the ESM Mermaid import in favour of the UMD `mermaid.min.js` already vendored. Run → pass.

- [ ] **Step 3: Port `diff.py`**

Port `tests/test_diff.py` (19 tests) replacing `Envelope(...)` construction with `VersionText(number=…, html=…, markdown=…)`. Port `src/diff.py` verbatim except `_comparable` reads `.markdown` instead of `.source.get("markdown")` and `.number` instead of `.version`. Run → pass.

- [ ] **Step 4: Selectors and anchor check**

`tests/publications/test_selectors.py`:

```python
from src.publications.selectors import Selector, anchor_present, text_of_html, validate_body
import pytest


def test_anchor_present_normalises_whitespace_and_tags():
    html = "<p>Revenue   grew <b>12%</b>\nin Q3.</p>"
    assert text_of_html(html) == "Revenue grew 12% in Q3."
    assert anchor_present(Selector(exact="grew 12% in"), text_of_html(html))
    assert not anchor_present(Selector(exact="fell"), text_of_html(html))


def test_validate_body_limits():
    with pytest.raises(ValueError):
        validate_body("x" * 10_001, "body")
```

Implement `src/publications/selectors.py` from the Hub's `Selector`, `_validate_body` (renamed `validate_body`) and limits, plus `text_of_html` (strip `<script>`/`<style>` blocks, then tags, unescape entities, collapse whitespace) and `anchor_present`. Run → pass.

- [ ] **Step 5: Export, tokens, designs, designkit, ids**

Port `src/export.py` → `src/publications/export_markdown.py` keeping only `SOURCE_*`, `slugify`, `_slug_core`, `_tidy`, `_build_converter`, `_converter`, `markdown_of_html`, and `head_source` rewritten to keyword args (`title, html, markdown_source`); port the matching subset of `tests/test_export.py` (skip vault tests). Port `src/tokens.py` and `tests/test_tokens.py` verbatim (module path only). Port `src/designkit.py` and `tests/test_designkit.py` verbatim. Port `src/designs.py`'s `validate_bundle`, constants and `BundleError` into `src/publications/designs.py` with `Settings` replaced by `DesignLimits` (fields: `max_bundle_bytes, max_per_owner, max_versions, max_versions_per_day, max_tokens, max_token_depth, max_alias_depth, max_components, max_component_bytes, max_guidance_bytes, max_palette, max_description_chars, max_font_links, font_hosts` and `token_limits() -> TokenLimits`); add the executable-content check and this test:

```python
def test_component_with_script_is_rejected(limits):
    bundle = _valid_bundle()
    bundle["components"][0]["html"] = '<div onclick="x()">hi</div>'
    with pytest.raises(BundleError) as exc:
        validate_bundle(bundle, limits=limits)
    assert any(f["code"] == "component_executable" for f in exc.value.findings)
```

Copy the ten example JSON files to `docs/examples/design-systems/` and port `tests/test_example_design_systems.py` to load them from there. Create `src/publications/ids.py`. Run: `.venv/bin/python -m pytest tests/publications -q` → pass.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock src/publications tests/publications docs/examples/design-systems
git commit -m "feat(publications): port builder, diff, selectors, export, tokens, designs, designkit"
```

---

### Task 5: `PublicationsService` (two-phase storage, versions, proposals, comments, guests, passwords, counters)

**Files:**
- Create: `src/publications/service.py`, `src/publications/errors.py`, `src/publications/secrets.py`.
- Test: `tests/publications/test_service.py` (uses a `FakeObjectStore` in `tests/publications/fakes.py` and the `pg_engine` fixture; pure unit parts run without PG by faking the repo).

**Interfaces:**
- Consumes: Task 1 (`publications_object_store`, `publications_limits`, `publications_config`), Task 2 repos, Task 3 access helpers, Task 4 pure modules, `app.auth.jwt.create_access_token/verify_token`, `argon2.PasswordHasher`.
- Produces `src.publications.errors`: `PublicationError(code: str, status: int, message: str, hint: str | None = None)` with subclasses raised by the service and translated by routers (`not_found` 404, `finalized` 409, `retention_full` 409, `stale_head` 409, `quota_exceeded` 429, `too_large` 413, `anchor_not_found` 422, `invalid_state` 409, `external_access_denied` 403, `password_required` 401, `password_wrong` 403, `design_system_invalid` 422).
- Produces `src.publications.secrets`: `hash_secret(s) -> str` / `verify_secret(hash, s) -> bool` (argon2), `mint_viewer_cookie(user_id, host, ttl_s=43200) -> str` (`create_access_token(user_id, "", timedelta(seconds=ttl_s), typ="pubview", extra_claims={"aud": host})`), `read_viewer_cookie(value, host) -> str | None`, `mint_unlock_cookie(share_id, epoch) -> str` (`typ="pubunlock"`), `read_unlock_cookie(value, share_id, epoch) -> bool`, `new_handoff_code() -> str`, `handoff_key(code) -> str`.
- Produces `src.publications.service.PublicationsService` (constructed with `repo`, `comments_repo`, `store`, `limits`, `config`; module-level `service() -> PublicationsService` builds it from the factories):
  - `create(*, actor, title, content: dict, visibility, instance_audience, accept_versions_mode, comments_mode, reader_menu, password, design_system_ref) -> dict` (content = `{"html": str, "markdown_source": str|None}` or `{"markdown": str}`); returns the publication row with `head_version=1` and reader URLs.
  - `submit_version(*, actor, publication_id, content, note, base_version, title, design_system_ref) -> dict` (state decided by `may_submit_version`; two-phase per spec §6; counters `versions/{pid}:{actor}/{day}`; retention check before reserving).
  - `promote(*, actor, publication_id, number, expected_head=None) -> dict`, `reject_or_withdraw(*, actor, publication_id, number) -> None`, `delete_live_version(*, actor, publication_id, number) -> None`, `set_head(*, actor, publication_id, mode, number=None) -> dict`.
  - `update_settings(*, actor, publication_id, **fields) -> dict` (status draft/final, modes, title, reader_menu, instance_audience), `set_visibility(*, actor, publication_id, visibility) -> dict` (refuses `public` when `external_access == "deny"`), `set_password(*, actor, publication_id, password | None) -> dict`, `rotate_link(*, actor, publication_id) -> dict`, `trash`, `restore`, `purge` (purge: `repo.delete` inside `engine.begin()` with `enqueue_blob_deletions` in the same transaction).
  - `open_thread(*, actor_or_guest, publication_id, version_number, selector: dict, body) -> dict` (verifies `anchor_present` against `text_of_html(self.read_html(...))`, counters `comments/{pid}:{actor}/{hour}`), `reply`, `resolve`, `delete_thread`.
  - `create_invitation(*, actor, publication_id, name) -> dict` (returns `secret` once), `revoke_invitation`, `resolve_guest(publication_id, invitation_id, secret) -> dict | None`.
  - `read_html(publication_id, number) -> Iterator[bytes]` (streams), `read_html_text(publication_id, number) -> str`, `read_source(publication_id, number) -> tuple[str, str] | None`, `presign_download(publication_id, number, *, kind: "raw"|"source") -> str`.
  - `diff(publication_id, a, b, fmt) -> tuple[str, str]`, `export_markdown(publication_id, number) -> tuple[filename, content_type, body, kind]`.
  - `reader_urls(pub) -> dict` (`url, raw_url, meta_url, versions_url, review_url` built from `https://{config.host}`).
  - `usage() -> dict`.

- [ ] **Step 1: Fakes and the first failing test**

`tests/publications/fakes.py`:

```python
class FakeObjectStore:
    def __init__(self): self.objects: dict[str, bytes] = {}; self.fail_put = False
    def put_bytes(self, key, data, md5): 
        if self.fail_put: raise RuntimeError("boom")
        self.objects[key] = data
    def get_bytes(self, key): return self.objects.get(key)
    def iter_bytes(self, key, chunk_size=1 << 20):
        if key not in self.objects: raise KeyError(key)
        data = self.objects[key]; yield from (data[i:i + chunk_size] for i in range(0, len(data), chunk_size))
    def delete_object(self, key): self.objects.pop(key, None)
    def list_keys(self, prefix): return iter([k for k in self.objects if k.startswith(prefix)])
    def presign_get(self, key, ttl_s=900): return f"https://signed.example/{key}?ttl={ttl_s}"
    def head_md5(self, key): return None
    def put_file(self, local_path, key, md5): self.objects[key] = open(local_path, "rb").read()
```

`tests/publications/test_service.py` (PG-backed; uses the `repos` bootstrap from Task 2's test):

```python
def test_create_publishes_v1_two_phase(svc, store):
    pub = svc.create(actor={"id": "u1"}, title=None, content={"markdown": "# Hello\n\ntext"}, visibility="instance",
                     instance_audience="shared", accept_versions_mode="off", comments_mode="anyone",
                     reader_menu=True, password=None, design_system_ref=None)
    assert pub["head_version"] == 1 and pub["title"] == "Hello"
    v = svc.repo.get_version(pub["id"], 1)
    assert v["state"] == "live" and store.objects[v["html_key"]].startswith(b"<!DOCTYPE html>")
    assert store.objects[v["source_key"]] == b"# Hello\n\ntext"
    assert pub["url"].startswith("https://hub.agnes.example.com/p/")


def test_upload_failure_leaves_no_live_version(svc, store):
    store.fail_put = True
    with pytest.raises(PublicationError) as exc:
        svc.create(actor={"id": "u1"}, title="x", content={"html": "<h1>x</h1>"}, visibility="public",
                   instance_audience="everyone", accept_versions_mode="off", comments_mode="off",
                   reader_menu=False, password=None, design_system_ref=None)
    assert exc.value.code == "storage_failed"
    assert svc.repo.list_all() == [] or all(v["state"] != "live" for p in svc.repo.list_all() for v in svc.repo.list_versions(p["id"], states=("live",)))


def test_open_thread_requires_anchor_in_version_text(svc):
    pub = svc.create(actor={"id": "u1"}, title="t", content={"html": "<p>Revenue grew 12%</p>"}, visibility="public",
                     instance_audience="everyone", accept_versions_mode="off", comments_mode="anyone",
                     reader_menu=True, password=None, design_system_ref=None)
    with pytest.raises(PublicationError) as exc:
        svc.open_thread(actor_or_guest={"user_id": "u1"}, publication_id=pub["id"], version_number=1,
                        selector={"exact": "fell"}, body="?")
    assert exc.value.code == "anchor_not_found"
    t = svc.open_thread(actor_or_guest={"user_id": "u1"}, publication_id=pub["id"], version_number=1,
                        selector={"exact": "grew 12%"}, body="source?")
    assert t["id"].startswith("pct_")


def test_final_freezes_versions_and_comments(svc):
    pub = svc.create(actor={"id": "u1"}, title="t", content={"html": "<p>a</p>"}, visibility="public",
                     instance_audience="everyone", accept_versions_mode="anyone", comments_mode="anyone",
                     reader_menu=True, password=None, design_system_ref=None)
    svc.update_settings(actor={"id": "u1"}, publication_id=pub["id"], status="final")
    with pytest.raises(PublicationError) as exc:
        svc.submit_version(actor={"id": "u1"}, publication_id=pub["id"], content={"html": "<p>b</p>"}, note=None,
                           base_version=1, title=None, design_system_ref=None)
    assert exc.value.code == "finalized"
```

Run → FAIL.

- [ ] **Step 2: Implement the service**

`src/publications/service.py` — the two-phase publish core (every other method follows the same transaction discipline):

```python
class PublicationsService:
    def __init__(self, *, repo, comments_repo, store, limits: dict, config: dict):
        self.repo, self.comments, self.store, self.limits, self.config = repo, comments_repo, store, limits, config

    # ---- content -----------------------------------------------------------
    def _build(self, content: dict, title: str | None) -> tuple[BuiltDocument, bytes | None, str | None]:
        if "html" in content:
            doc = build_from_html(content["html"], title)
            src = content.get("markdown_source")
            return doc, (src.encode() if src else None), ("source.md" if src else None)
        if "markdown" in content:
            doc = build_from_markdown(content["markdown"], title)
            return doc, content["markdown"].encode(), "source.md"
        raise PublicationError("invalid_content", 400, "send exactly one of html or markdown")

    def _write_version(self, *, publication_id: str, actor: dict, content: dict, title: str | None,
                       note: str | None, base_version: int | None, design_system_ref: str | None,
                       state: str) -> dict:
        doc, source_bytes, source_name = self._build(content, title)
        html_bytes = doc.html.encode("utf-8")
        if len(html_bytes) > self.limits["max_html_bytes"]:
            raise PublicationError("too_large", 413, f"built HTML exceeds {self.limits['max_html_bytes']} bytes")
        day = _utc_day()
        with self.repo.engine.begin() as conn:                                   # transaction A
            self._check_retention(conn, publication_id, state)
            key = f"{publication_id}:{actor.get('id') or actor.get('guest_id')}"
            if self.repo.bump_counter(conn, "versions", key, day) > self.limits["max_versions_per_day"]:
                raise PublicationError("quota_exceeded", 429, "daily version limit reached for this publication")
            number = self.repo.allocate_version_number(conn, publication_id)
            html_key = f"publications/{publication_id}/v{number}/index.html"
            source_key = f"publications/{publication_id}/v{number}/{source_name}" if source_name else None
            self.repo.reserve_version(conn, publication_id, number, author_user_id=actor.get("id"),
                                      author_agent_id=actor.get("agent_id"), title=doc.title, note=note,
                                      base_version=base_version, source_type=doc.source_type,
                                      html_key=html_key, source_key=source_key, design_system_ref=design_system_ref)
        try:                                                                       # upload
            self.store.put_bytes(html_key, html_bytes, _md5(html_bytes))
            if source_key and source_bytes is not None:
                self.store.put_bytes(source_key, source_bytes, _md5(source_bytes))
        except Exception as exc:
            self._abort_reserved(publication_id, number, html_key, source_key)
            raise PublicationError("storage_failed", 503, "could not store the document; nothing was published") from exc
        with self.repo.engine.begin() as conn:                                   # transaction B
            self.repo.finalize_version(conn, publication_id, number, state=state, html_bytes=len(html_bytes),
                                       source_bytes=len(source_bytes or b""), html_sha256=hashlib.sha256(html_bytes).hexdigest())
            if state == "live":
                self.repo.recompute_head(conn, publication_id)
                self.repo.update_settings_in(conn, publication_id, design_system_ref=design_system_ref)
        return self.repo.get_version(publication_id, number)

    def _abort_reserved(self, publication_id, number, html_key, source_key):
        for k in (html_key, source_key):
            if k:
                try: self.store.delete_object(k)
                except Exception: log.warning("publications: cleanup of %s failed; reserved-expiry will retry", k)
        try:
            with self.repo.engine.begin() as conn:
                self.repo.delete_version(conn, publication_id, number)
        except Exception:
            log.exception("publications: could not delete reserved row %s/%s; expiry job will", publication_id, number)
```

`_check_retention(conn, publication_id, state)` counts live/proposed versions and raises `retention_full` with hint `"delete an old version (never the head, a pinned or a commented one) or trash the publication"`. `purge`:

```python
    def purge(self, *, actor, publication_id):
        pub = self._require(publication_id)
        with self.repo.engine.begin() as conn:
            keys = self.repo.delete_in(conn, publication_id)          # rows gone (cascade)
            self.repo.enqueue_blob_deletions(conn, publication_id, keys)  # same transaction (spec §6)
```

Passwords hash with `argon2.PasswordHasher().hash`; `set_password` bumps `password_epoch`; `rotate_link` sets `share_id = new_id()` and bumps `password_epoch` (so unlock cookies die) and revokes nothing else (invitations are keyed by publication id, spec says rotation invalidates them → set `revoked_at` on all open invitations). `open_thread` verifies `anchor_present(Selector.from_dict(selector), text_of_html(self.read_html_text(pid, n)))`.

Run: `.venv/bin/python -m pytest tests/publications/test_service.py -q` → pass.

- [ ] **Step 3: Commit**

```bash
git add src/publications/service.py src/publications/errors.py src/publications/secrets.py tests/publications/fakes.py tests/publications/test_service.py
git commit -m "feat(publications): service with two-phase storage, versions, comments, guests, passwords"
```

---

### Task 6: Main-origin REST API, audit posture, docs inventory, parity sweeps

**Files:**
- Create: `app/api/publications.py`, `app/api/publication_comments.py`, `app/api/design_systems.py`, `app/api/publications_admin.py`.
- Modify: `app/main.py` (include the four routers near `issues_router`), `app/api/chat_session_files.py` (new `POST /sessions/{chat_id}/files/publish`), `app/api/collections.py` (new `POST /{collection_id}/files/{file_id}/publish`).
- Modify: `src/audit_posture.py` (`POSTURE`, `READ_POSTURE`), `docs/api-reference.md` (new §"Publications" + inventory rows), `tests/test_documentation_api_triple_surface.py::_COHORT`, `tests/db_pg/test_get_status_parity_sweep.py` and `test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`).
- Test: `tests/test_publications_api.py` (TestClient over `shared_app` with the service faked through `app.api.publications._service` dependency; PG-backed variants in `tests/db_pg/test_publications_api_pg.py`).

**Interfaces:**
- Consumes: Task 5 service, Task 3 `require_publication_level`, `get_current_user`, `require_admin`, `_err` helper convention.
- Produces the routes of spec §13 (all under `/api`):

| Method & path | Dependency | Audit action |
|---|---|---|
| `GET /api/publications` | `get_current_user` | `READ_POSTURE: publication.read` |
| `POST /api/publications` | `get_current_user` (403 for restricted principals is NOT applied: an `AgentPrincipal` may publish; owner = `human_id`) | `publication.create` |
| `GET /api/publications/{publication_id}` | `require_publication_level("read")` | `publication.read` |
| `PATCH /api/publications/{publication_id}` | `require_publication_level("manage")` | `publication.settings.update` |
| `PUT /api/publications/{publication_id}/visibility` | `require_publication_level("owner")` | `publication.visibility.update` |
| `PUT /api/publications/{publication_id}/password`, `DELETE …/password` | owner | `publication.password.set` / `.clear` |
| `POST …/rotate-link` | owner | `publication.link.rotate` |
| `DELETE /api/publications/{publication_id}` | manage | `publication.trash` |
| `POST …/restore` | manage | `publication.restore` |
| `DELETE …/purge` | owner | `publication.purge` |
| `POST …/versions` | `require_publication_level("read")` + `may_submit_version` (403 `proposals_closed`) | `publication.version.submit` |
| `GET …/versions`, `GET …/versions/{number}` | read (proposals filtered per §7) | `publication.read` |
| `POST …/versions/{number}/promote` | manage | `publication.version.promote` |
| `DELETE …/versions/{number}` | read + (manage or own proposal) | `publication.version.reject` / `.delete` |
| `PUT …/head` | manage | `publication.head.pin` |
| `GET …/diff/{spec}` | read | `publication.read` |
| `GET …/comments`, `POST …/comments`, `POST …/comments/{thread_id}/replies`, `POST …/comments/{thread_id}/resolve`, `DELETE …/comments/{thread_id}` | read + `may_comment` / own-thread rules | `publication.comment.*` |
| `GET/POST …/invitations`, `DELETE …/invitations/{invitation_id}` | manage | `publication.invitation.*` |
| `POST /api/admin/publications/{publication_id}/transfer-ownership` | `require_admin` | `publication.ownership.transfer` |
| `GET /api/admin/publications/usage` | `require_admin` | `READ_POSTURE: publication.usage` |
| `GET/POST /api/design-systems`, `GET/PUT/DELETE /api/design-systems/{ref}`, `POST …/{ref}/versions`, `POST …/{ref}/fork`, `DELETE …/{ref}/versions/{number}` | `get_current_user` (+ owner check inside for mutations) | `design_system.*` |
| `POST /api/chat/sessions/{chat_id}/files/publish` | `require_chat_access` | `publication.create` |
| `POST /api/collections/{collection_id}/files/{file_id}/publish` | `get_current_user` + collection read | `publication.create` |

Body models: `PublicationCreate(title: str|None, html: str|None, markdown: str|None, markdown_source: str|None, visibility: Literal[...]|None, instance_audience, accept_versions_mode, comments_mode, reader_menu: bool|None, password: str|None, design_system: str|None)`; `VersionSubmit(html, markdown, markdown_source, title, note: str|None = Field(max_length=500), base_version: int, design_system)`; `HeadUpdate(mode: Literal["latest","pinned"], number: int|None)`; `ThreadCreate(version: int, selector: dict, body: str)`; `ReplyCreate(body)`; `ResolveBody(resolved: bool)`; `InvitationCreate(name: str = Field(max_length=120))`; `PublishFromFile(path: str | None, title: str|None, visibility, design_system)`. Every response that returns a publication carries `reader_urls()`.

- [ ] **Step 1: Failing API test**

`tests/test_publications_api.py`:

```python
def test_create_and_read_roundtrip(client, fake_service, auth_headers):
    r = client.post("/api/publications", json={"markdown": "# Q3"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["head_version"] == 1 and body["url"].startswith("https://hub.")
    r2 = client.get(f"/api/publications/{body['id']}", headers=auth_headers)
    assert r2.status_code == 200 and r2.json()["title"] == "Q3"


def test_non_visible_publication_is_404_not_403(client, fake_service, other_user_headers, created_pub):
    r = client.get(f"/api/publications/{created_pub['id']}", headers=other_user_headers)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "publication_not_found"


def test_visibility_public_refused_when_external_access_denied(client, fake_service, auth_headers, created_pub, monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {**fake_service.config, "external_access": "deny"})
    r = client.put(f"/api/publications/{created_pub['id']}/visibility", json={"visibility": "public"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "external_access_denied"
```

Run → FAIL (404 route missing).

- [ ] **Step 2: Implement the routers**

`app/api/publications.py` — skeleton showing the conventions every route follows:

```python
router = APIRouter(prefix="/api/publications", tags=["publications"])


def _service():
    from src.publications.service import service
    return service()


def _translate(exc: PublicationError) -> HTTPException:
    detail = {"error": exc.code, "message": exc.message}
    if exc.hint:
        detail["hint"] = exc.hint
    return HTTPException(status_code=exc.status, detail=detail)


@router.post("", status_code=201)
async def create_publication(body: PublicationCreate, user: Any = Depends(get_current_user), svc=Depends(_service)):
    cfg = publications_config()
    actor = {"id": human_id(user), "agent_id": getattr(user, "agent_id", None)}
    try:
        pub = svc.create(actor=actor, title=body.title, content=body.content(), visibility=body.visibility or cfg["default_visibility"],
                         instance_audience=body.instance_audience or "shared", accept_versions_mode=body.accept_versions_mode or "off",
                         comments_mode=body.comments_mode or "anyone", reader_menu=cfg["reader_menu_default"] if body.reader_menu is None else body.reader_menu,
                         password=body.password, design_system_ref=body.design_system)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=actor["id"], action="publication.create", resource=pub["id"], params={"visibility": pub["visibility"], "source_type": pub["source_type"]})
    return pub


@router.post("/{publication_id}/versions", status_code=201)
async def submit_version(body: VersionSubmit, ctx=Depends(require_publication_level("read")), svc=Depends(_service)):
    user, pub, level = ctx
    if may_submit_version(level, pub) is None:
        raise HTTPException(403, detail={"error": "proposals_closed"})
    try:
        v = svc.submit_version(actor={"id": human_id(user), "agent_id": getattr(user, "agent_id", None)}, publication_id=pub["id"],
                               content=body.content(), note=body.note, base_version=body.base_version, title=body.title,
                               design_system_ref=body.design_system)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.version.submit", resource=pub["id"], params={"number": v["number"], "state": v["state"]})
    return {**v, **svc.reader_urls(pub)}
```

`PublicationCreate.content()` returns `{"html": …, "markdown_source": …}` or `{"markdown": …}` and raises `HTTPException(400, {"error": "invalid_content"})` when both or neither is given.

The chat/Library `publish` routes reuse the byte-reading branches of `save_session_file_as_artefact` / `raw_file` (`fetch_engine_file_bytes` or `_resolve_file_or_404(...).read_bytes()`; `_blob_path_or_404(row).read_bytes()`), choose `{"html": text}` for `.html/.htm` and `{"markdown": text}` for `.md/.markdown` (415 otherwise), and call `svc.create`.

- [ ] **Step 3: Posture, docs, cohort, sweeps**

`src/audit_posture.py`: one `POSTURE` line per mutating route and `READ_POSTURE` lines for the GETs (`"GET /api/publications": "publication.read"`, …, `"GET /api/admin/publications/usage": "publication.usage"`). `docs/api-reference.md`: new section "Publications — `/api/publications`" with the endpoint table above and the inventory appendix rows. `_COHORT` entries, e.g. `"/api/publications": ("publish list", "publication_list")`, `"/api/publications/{publication_id}/versions": ("publish propose", "publication_propose")` (one per path; the CLI/MCP names come from Tasks 9 and 10). Add every route to both `_PG_ONLY_ROUTE_EXEMPTIONS` dicts with reason `"publications tables are PG-only (0122_publications)"`.

Run: `.venv/bin/python -m pytest tests/test_publications_api.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py tests/test_route_auth_guard.py tests/db_pg/test_pg_only_route_exemption_mechanism.py -q` → pass (the triple-surface CLI/MCP assertions stay red until Tasks 9–10 land; run those two test functions again after Task 10).

- [ ] **Step 4: Commit**

```bash
git add app/api/publications.py app/api/publication_comments.py app/api/design_systems.py app/api/publications_admin.py app/main.py app/api/chat_session_files.py app/api/collections.py src/audit_posture.py docs/api-reference.md tests/test_documentation_api_triple_surface.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py tests/test_publications_api.py
git commit -m "feat(publications): REST API, audit posture, docs inventory"
```

---

### Task 7: Publications host — middleware, reader router, headers, handoff, unlock, guests, review and versions pages

**Files:**
- Create: `app/publications/host_middleware.py`, `app/publications/reader_auth.py`, `app/publications/headers.py`, `app/api/publications_reader.py`, `app/publications/pages.py` (ported chrome), `app/web/static/publications/reader-menu.js`, `app/web/static/publications/review-helper.js`, `app/web/static/publications/review.js`, `app/web/static/publications/review.css`, `app/web/static/publications/menu.css`.
- Modify: `app/main.py:2845` (add `PublicationsHostMiddleware` right after `DataAppSubdomainMiddleware`), `app/web/router.py` (new `GET /publications/handoff`), `app/main.py` (include `publications_reader_router` mounted at internal prefix `/_pub`).
- Test: `tests/test_publications_host.py`, `tests/test_publications_headers.py`, `tests/test_publications_handoff.py`, `tests/test_publications_unlock_guest.py`.

**Interfaces:**
- Consumes: Task 5 service and secrets, `app.coordination.coordination()` (`kv_set/kv_delete` single-use), `app.auth.rate_limit.limiter`, `app.web.cover_files.VersionedStaticFiles`, Hub `src/pages.py` functions `artifact_frame_page`→dropped (plain pages), `review_page`, `versions_page`, `visual_diff_page`, `design_systems_page`, `design_system_page`, `reader_menu_html`, `unlock_page`, and the inline JS/CSS constants `_MENU_CSS`, `_MENU_JS`, `_REVIEW_CSS`, `_ANNOTATION_JS`, `_REVIEW_JS` (moved into the static files above, endpoint names rewritten from `/a/{id}` to `/p/{share_id}` and `/api/artifacts` to the reader-host comment routes).
- Produces:
  - `app.publications.host_middleware.PublicationsHostMiddleware` — pure ASGI; when `publications_config()["host"]` is set and `Host` (port stripped) equals it, sets `scope["agnes_publications_host"] = True` and rewrites `path` to `"/_pub" + path`; otherwise passes through; a request whose path already starts with `/_pub` on the main host gets `404` (test-enforced).
  - `app.publications.headers.CONTENT_CSP` (the exact string of spec §8.1), `FRAME_CSP` (same with `frame-ancestors 'self'`), `apply_content_headers(response, *, frame: bool = False) -> None`, `apply_chrome_headers(response) -> None` (main security-header set + `X-Robots-Tag`), and a `PublicationsSecurityHeadersMiddleware`-free design: the router sets headers explicitly and `tests/test_publications_headers.py` walks every route of `publications_reader_router` with a fake service and asserts the header set (content routes) or `noindex` (others).
  - `app.publications.reader_auth.ReaderContext(publication: dict, actor: dict | None, level: str | None, guest: dict | None, unlocked: bool)` and `resolve_reader_context(request, share_id, *, need: "read"|"meta") -> ReaderContext` implementing spec §8: trashed → 404; `pub_session` cookie → user (`read_viewer_cookie(value, host)`) → `effective_level`; `Authorization: Bearer` PAT → `resolve_token_to_user` → level; `X-Publication-Guest` header / `guest` query → `service().resolve_guest`; password gate: `password_hash` set and actor level < manage and not guest and no valid `pub_unlock_{share_id}` cookie and no matching `X-Publication-Password` → `PasswordRequired` (HTML form for browsers, `401` JSON otherwise); `visibility == "instance"` and no actor/guest → `HandoffRedirect` (HTML) or `401` (JSON). **Never reads the `access_token` cookie** (it may be present when data-apps widened the cookie domain; a test asserts a valid `access_token` alone yields 401/redirect).
  - Reader routes in `app/api/publications_reader.py` (`APIRouter(prefix="/_pub")`), all of spec §8's table: `/p/{share_id}`, `/raw`, `/source`, `/meta`, `/live`, `/v/{n}`, `/versions`, `/diff/{spec}`, `/comments` (GET/POST), `/comments/{thread_id}/replies`, `/comments/{thread_id}/resolve`, `DELETE /comments/{thread_id}`, `/review`, `/review/frame`, `/export/markdown`, `POST /unlock`, `/guest`, `/ds`, `/ds/{ref}`, `/ds/{ref}/{versions,bundle,tokens,css,starter,guidance}`, `/context`, `/llms.txt`, `/health`, `GET /_handoff`, `GET /_static/{name}` (allowlist: `mermaid.min.js`, `highlight.min.js`, `highlight.min.css` from `app/web/static/vendor/` and the five publication files; anything else 404; immutable cache headers).
  - `GET /publications/handoff?share=&n=` on the main origin (`app/web/router.py`): requires a session (`get_current_user`; unauthenticated → login redirect with `next`), loads the publication by share id, `effective_level` must be ≥ read (else 404), stores `coordination().kv_set(handoff_key(code), json.dumps({"user_id", "share_id", "nonce_hash", "host"}), ttl_s=60)`, redirects to `https://{host}/_handoff?c={code}`.
  - Reader `/_handoff`: `kv_delete` (single use), verify `sha256(pub_hs cookie) == nonce_hash` and `host` match, mint `pub_session` (host-only, `Secure`, `HttpOnly`, `SameSite=Lax`, 12 h), clear `pub_hs`, `log_safe(action="publication.viewer_session")`, redirect to `/p/{share_id}`.
  - Head document response: `StreamingResponse(svc.read_html(...))` with `CONTENT_CSP`; when `pub["reader_menu"]` the stream is chained with `b'\n<script src="/_static/reader-menu.js" data-share="…"></script>'`; `/raw` is byte-exact (no injection), `?download=1` → `RedirectResponse(svc.presign_download(...))`.
  - `/review` renders `pages.review_page(...)` chrome with `apply_chrome_headers`; `/review/frame?v=n` streams the version plus `<script src="/_static/review-helper.js"></script>` with `FRAME_CSP`.
  - Rate limits: `@limiter.limit("30/hour")` on `POST /unlock` and on guest resolution failures (keyed by IP), plus a per-publication hourly counter `unlock/{share_id}` capped at 500.

- [ ] **Step 1: Failing middleware and header tests**

`tests/test_publications_host.py`:

```python
def test_host_match_rewrites_path(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": "hub.agnes.example.com"})
    seen = {}
    async def inner(scope, receive, send): seen.update(scope)
    mw = PublicationsHostMiddleware(inner)
    asyncio.run(mw({"type": "http", "path": "/p/abc", "headers": [(b"host", b"hub.agnes.example.com:443")]}, None, None))
    assert seen["path"] == "/_pub/p/abc" and seen["agnes_publications_host"] is True


def test_internal_prefix_on_main_host_is_404(client):
    assert client.get("/_pub/p/abc").status_code == 404
```

`tests/test_publications_headers.py`:

```python
CONTENT_ROUTES = ["/p/{s}", "/p/{s}/raw", "/p/{s}/v/1", "/p/{s}/review/frame"]

@pytest.mark.parametrize("path", CONTENT_ROUTES)
def test_content_routes_carry_sandbox_csp(reader_client, share_id, path):
    r = reader_client.get(path.format(s=share_id))
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts allow-popups allow-downloads;")
    assert "allow-same-origin" not in csp and "connect-src 'none'" in csp and "worker-src 'none'" in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "private, no-store" and r.headers["x-robots-tag"].startswith("noindex")
    if path.endswith("/review/frame"):
        assert "frame-ancestors 'self'" in csp
    else:
        assert "frame-ancestors 'none'" in csp


def test_every_reader_route_is_covered_by_header_test(reader_router):
    content = {r.path for r in reader_router.routes if getattr(r, "publication_content", False)}
    assert content == {"/_pub" + p.replace("{s}", "{share_id}") for p in CONTENT_ROUTES}
```

(`publication_content=True` is set via `router.add_api_route(..., openapi_extra=...)`-style tagging: mark content routes with a decorator `_content_route` that sets `route.publication_content = True` after registration.)

`tests/test_publications_handoff.py`:

```python
def test_instance_publication_redirects_to_handoff_and_back(client, reader_client, share_id, auth_cookies):
    r = reader_client.get(f"/p/{share_id}", follow_redirects=False)
    assert r.status_code == 302 and "/publications/handoff?share=" in r.headers["location"]
    nonce = reader_client.cookies["pub_hs"]
    r2 = client.get(r.headers["location"], cookies=auth_cookies, follow_redirects=False)
    assert r2.status_code == 302 and r2.headers["location"].startswith("https://hub.agnes.example.com/_handoff?c=")
    r3 = reader_client.get(r2.headers["location"].split("hub.agnes.example.com")[1], follow_redirects=False)
    assert r3.status_code == 302 and r3.headers["location"] == f"/p/{share_id}" and "pub_session" in r3.cookies
    assert reader_client.get(f"/p/{share_id}").status_code == 200


def test_handoff_code_is_single_use_and_nonce_bound(client, reader_client, share_id, auth_cookies):
    ...  # second redemption -> 400 handoff_invalid; wrong pub_hs cookie -> 400


def test_main_session_cookie_alone_never_authorises_reader(reader_client, share_id, auth_cookies):
    reader_client.cookies.set("access_token", auth_cookies["access_token"])
    assert reader_client.get(f"/p/{share_id}", follow_redirects=False).status_code == 302
```

Run → FAIL.

- [ ] **Step 2: Implement middleware, headers, reader auth, router, handoff**

`app/publications/headers.py`:

```python
CONTENT_CSP = (
    "sandbox allow-scripts allow-popups allow-downloads; default-src 'none'; "
    "script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
    "font-src data:; media-src data: blob:; connect-src 'none'; worker-src 'none'; frame-src 'none'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
FRAME_CSP = CONTENT_CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), midi=(), display-capture=(), fullscreen=(self)"


def apply_content_headers(response, *, frame: bool = False) -> None:
    h = response.headers
    h["content-security-policy"] = FRAME_CSP if frame else CONTENT_CSP
    h["x-content-type-options"] = "nosniff"
    h["referrer-policy"] = "no-referrer"
    h["cache-control"] = "private, no-store"
    h["cross-origin-opener-policy"] = "same-origin"
    h["permissions-policy"] = PERMISSIONS_POLICY
    h["x-robots-tag"] = "noindex, nofollow"
    h["link"] = '</context>; rel="describedby", </llms.txt>; rel="help"'
```

`app/publications/host_middleware.py` mirrors `DataAppSubdomainMiddleware` (host compare, path rewrite, no cookie reading). Register in `app/main.py` immediately after `app.add_middleware(DataAppSubdomainMiddleware)`. The reader router is included with `app.include_router(publications_reader_router)`; a tiny dependency `_require_host_scope(request)` on the router raises 404 unless `request.scope.get("agnes_publications_host")`.

`app/publications/reader_auth.py::resolve_reader_context` as described in Interfaces; head route:

```python
@router.get("/p/{share_id}", response_class=StreamingResponse)
@_content_route
async def head_document(share_id: str, request: Request, ctx: ReaderContext = Depends(_reader("read"))):
    pub = ctx.publication
    if pub["head_version"] is None:
        raise HTTPException(404, detail={"error": "no_live_version"})
    svc = service()
    body = svc.read_html(pub["id"], pub["head_version"])
    if pub["reader_menu"]:
        body = _chain(body, f'\n<script src="/_static/reader-menu.js" data-share="{pub["share_id"]}"></script>'.encode())
    resp = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(resp)
    return resp
```

`_bounded` acquires the process semaphore (`asyncio.Semaphore(limits["max_concurrent_streams"])`) and runs the sync iterator through `asyncio.to_thread` per chunk; on `CancelledError` it closes the iterator.

Move the Hub's inline JS/CSS into the five static files; `review.js` calls `/p/{share_id}/comments…` on the reader host with `credentials: "same-origin"` and the `X-Publication-Guest` header when `location.hash` carries `#invite=`; `review-helper.js` is the Hub's `_ANNOTATION_JS` with the `postMessage` target `"*"` replaced by the review origin passed through a `data-origin` attribute.

- [ ] **Step 3: Run and commit**

Run: `.venv/bin/python -m pytest tests/test_publications_host.py tests/test_publications_headers.py tests/test_publications_handoff.py tests/test_publications_unlock_guest.py -q` → pass.

```bash
git add app/publications/host_middleware.py app/publications/reader_auth.py app/publications/headers.py app/api/publications_reader.py app/publications/pages.py app/web/static/publications app/main.py app/web/router.py tests/test_publications_host.py tests/test_publications_headers.py tests/test_publications_handoff.py tests/test_publications_unlock_guest.py
git commit -m "feat(publications): reader host with sandbox CSP, handoff sessions, unlock, guests, review"
```

---

### Task 8: Worker jobs and scheduler entries

**Files:**
- Create: `src/publications/gc.py`.
- Modify: `app/worker/kinds.py` (three `register_kind` entries), `app/api/publications_admin.py` (`POST /api/admin/publications/gc`, `require_admin`, enqueues the three kinds), `services/scheduler/__main__.py` (job tuple `("publications-gc", "daily 05:45", "/api/admin/publications/gc", "POST", 900)`), `src/audit_posture.py`.
- Test: `tests/publications/test_gc.py`, existing `tests/test_worker_kinds.py`-style registry test.

**Interfaces:**
- Produces `src.publications.gc.drain_blob_deletions(*, repo, store, limit=100) -> dict` (`{"deleted": n, "failed": m}`; idempotent; `attempts += 1`, `last_error` on failure, `done_at` on success), `expire_reserved(*, repo, store, grace_seconds) -> dict`, `reconcile(*, repo, store, grace_seconds) -> dict` (`{"unknown_deleted": n, "missing": [keys]}`; unknown keys under `publications/` or `design-systems/` older than grace → delete; referenced-but-missing → returned and logged as `publication.blob_missing`).
- Job kinds `"publications-blob-delete"`, `"publications-reserved-expire"`, `"publications-reconcile"` (`LIGHT_LANE`, `retry_in_seconds=600`; reconcile takes the lease `publications-reconcile` via `coordination().lease_acquire`).

- [ ] **Step 1: Failing GC tests**

```python
def test_drain_deletes_and_marks_done(repos, store):
    store.objects["k1"] = b"x"
    with repos.engine.begin() as conn:
        repos.enqueue_blob_deletions(conn, "p1", ["k1"])
    out = drain_blob_deletions(repo=repos, store=store)
    assert out == {"deleted": 1, "failed": 0} and "k1" not in store.objects and repos.pending_blob_deletions() == []


def test_reconcile_deletes_unknown_but_keeps_recent(repos, store, monkeypatch):
    store.objects["publications/zzz/v9/index.html"] = b"orphan"
    monkeypatch.setattr("src.publications.gc._object_age_seconds", lambda store, key: 10_000)
    out = reconcile(repo=repos, store=store, grace_seconds=900)
    assert out["unknown_deleted"] == 1
```

- [ ] **Step 2: Implement, register, schedule, commit**

Implement per Interfaces (`_object_age_seconds` uses `head_md5`-style metadata; when the store cannot answer an age, treat as old only if the key is absent from `all_referenced_keys()` AND from the outbox AND not `reserved`). Register the kinds next to `webhook-deliver`; add the admin trigger route (`POSTURE: "POST /api/admin/publications/gc": "publication.gc"`), the scheduler tuple, the `_COHORT` entry `("admin publications gc", "admin_publications_gc")`. Run tests, then:

```bash
git add src/publications/gc.py app/worker/kinds.py app/api/publications_admin.py services/scheduler/__main__.py src/audit_posture.py tests/publications/test_gc.py tests/test_documentation_api_triple_surface.py
git commit -m "feat(publications): blob-deletion outbox drain, reserved expiry, bucket reconcile"
```

---

### Task 9: CLI (`agnes publish`, `agnes design-system`, `agnes admin publications`)

**Files:**
- Create: `cli/commands/publish.py`, `cli/commands/design_system.py`, `cli/commands/admin_publications.py`.
- Modify: `cli/main.py` (`app.add_typer(publish_app, name="publish")`, `app.add_typer(design_system_app, name="design-system")`), `cli/commands/admin.py` (`admin_app.add_typer(admin_publications_app, name="publications")`), `cli/query_hints.py` (`publication_not_found_hint(ref) -> str`).
- Test: `tests/cli/test_publish_cli.py` (Typer `CliRunner` with `respx`-mocked `api_*`).

**Interfaces:**
- Commands (all 1:1 with Task 6 routes; `--json` on every read; `--limit` on `list`):
  `agnes publish create (--html FILE | --markdown FILE) [--markdown-source FILE] [--title] [--visibility instance|public] [--audience everyone|shared] [--accept-versions off|anyone|shared] [--comments anyone|shared|off] [--password] [--design-system REF]`,
  `agnes publish update ID (--html|--markdown) [--markdown-source] [--title] [--note] --base-version N` (POST versions; prints `live`/`proposed`),
  `agnes publish propose` (alias of `update` for non-owners; same endpoint),
  `agnes publish promote ID N [--expected-head N]`, `agnes publish reject ID N`, `agnes publish head ID (latest | N)`,
  `agnes publish list [--status] [--limit] [--json]`, `agnes publish show ID`, `agnes publish versions ID`, `agnes publish diff ID A..B [--format unified|json|html]`,
  `agnes publish comments ID [--version N]`, `agnes publish comment ID --version N --quote TEXT --body TEXT [--prefix] [--suffix]`, `agnes publish resolve ID THREAD [--reopen]`,
  `agnes publish share ID --group G --level read|contribute|manage` / `--remove G`, `agnes publish visibility ID instance|public`, `agnes publish password ID [--clear]` (prompts hidden), `agnes publish rotate-link ID`, `agnes publish trash ID`, `agnes publish restore ID`, `agnes publish purge ID --yes`, `agnes publish invite ID --name NAME`, `agnes publish invitations ID`, `agnes publish revoke-invite ID INV`,
  `agnes design-system list|show REF|register FILE.json|version REF FILE.json|fork REF --slug S --name N|delete REF --yes`,
  `agnes admin publications usage [--json]`, `agnes admin publications transfer ID --to USER`, `agnes admin publications gc`.
- "Not found" output: `publication_not_found_hint(ref)` → `"No publication <ref>. List yours with `agnes publish list`; a share id from a link is not the API id — ask the owner for the publication id."`.

- [ ] **Step 1: Failing CLI test**

```python
def test_create_from_markdown_prints_url(runner, respx_mock, tmp_path):
    md = tmp_path / "r.md"; md.write_text("# R")
    respx_mock.post("http://test/api/publications").mock(return_value=httpx.Response(201, json={"id": "p1", "url": "https://hub.agnes.example.com/p/p1", "head_version": 1, "title": "R"}))
    r = runner.invoke(app, ["publish", "create", "--markdown", str(md)])
    assert r.exit_code == 0 and "https://hub.agnes.example.com/p/p1" in r.output


def test_show_not_found_hints(runner, respx_mock):
    respx_mock.get("http://test/api/publications/nope").mock(return_value=httpx.Response(404, json={"detail": {"error": "publication_not_found"}}))
    r = runner.invoke(app, ["publish", "show", "nope"])
    assert r.exit_code == 1 and "agnes publish list" in r.output
```

- [ ] **Step 2: Implement (pattern from `cli/commands/admin_data_package.py`), register, run, commit**

Each command builds the JSON body, calls `api_get/api_post/api_put/api_patch/api_delete`, on non-2xx prints `detail.message` + `hint` (and the not-found hint on 404), on `--json` echoes the body, otherwise a compact table (`typer.echo` with fixed columns). Run `tests/cli/test_publish_cli.py` and `tests/test_documentation_api_triple_surface.py::test_cli_subcommands_registered` → pass.

```bash
git add cli/commands/publish.py cli/commands/design_system.py cli/commands/admin_publications.py cli/main.py cli/commands/admin.py cli/query_hints.py tests/cli/test_publish_cli.py
git commit -m "feat(publications): agnes publish / design-system / admin publications CLI"
```

---

### Task 10: MCP foundation tools and the marketplace skill

**Files:**
- Modify: `app/api/mcp/foundation_tools.py` (13 tools + `FOUNDATION_TOOL_NAMES` entries + `TOOL_DOCS` entries), `tests/test_mcp_tool_parity.py` (no stdio change; HTTP transports pick them up).
- Create: `src/_builtin_marketplace/plugins/publication-publisher/` (follow the layout of `src/_builtin_marketplace/plugins/agnes-analyst/` — plugin manifest plus `skills/publication-publisher/SKILL.md`), ported from the Hub's `skills/artifact-publisher/SKILL.md` with every `/api/artifacts` → `/api/publications`, `/a/{id}` → `/p/{share_id}`, Storage-token auth → Agnes PAT (`Authorization: Bearer`), and the git/vault/webhook sections removed.
- Test: `tests/test_publications_mcp.py`.

**Interfaces:**
- Tools (`@tool(read_only=…)`, each an `httpx` call to the Task 6 routes with `headers_fn()`): `publication_create(html: str|None=None, markdown: str|None=None, markdown_source: str|None=None, title: str|None=None, visibility: str|None=None, design_system: str|None=None) -> dict`, `publication_update(publication_id, base_version: int, html=None, markdown=None, markdown_source=None, title=None, note=None) -> dict`, `publication_propose` (same signature; documented as "lands as a proposal unless you manage it"), `publication_promote(publication_id, number, expected_head=None)`, `publication_get(publication_id)`, `publication_list(status=None, limit=50)`, `publication_versions(publication_id)`, `publication_diff(publication_id, a, b, format="unified")`, `publication_comments(publication_id, version=None)`, `publication_comment(publication_id, version, quote, body, prefix="", suffix="")`, `publication_share(publication_id, group_id, level)`, `design_system_list()`, `design_system_get(ref)`.
- Docstrings carry the operating rules from spec §15 (read meta/versions/comments before contributing; always send `markdown_source` with HTML; always send `base_version`; stop when `status == "final"`).

- [ ] **Step 1: Failing parity test addition**

```python
def test_publication_tools_registered():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    for name in ("publication_create", "publication_update", "publication_propose", "publication_promote", "publication_get",
                 "publication_list", "publication_versions", "publication_diff", "publication_comments", "publication_comment",
                 "publication_share", "design_system_list", "design_system_get"):
        assert name in FOUNDATION_TOOL_NAMES
```

- [ ] **Step 2: Implement (pattern `store_publish_markdown`), port the skill, run, commit**

Run `tests/test_publications_mcp.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q` → pass.

```bash
git add app/api/mcp/foundation_tools.py src/_builtin_marketplace/plugins/publication-publisher tests/test_publications_mcp.py
git commit -m "feat(publications): MCP publication_* tools and publication-publisher skill"
```

---

### Task 11: Web UI — Publications section, detail, Publish actions, rail entry

**Files:**
- Create: `app/web/templates/publications.html`, `app/web/templates/publication_detail.html`, `app/web/templates/publications_design_systems.html`, `app/web/static/js/publications.js`.
- Modify: `app/web/router.py` (`GET /publications`, `GET /publications/{publication_id}`, `GET /publications/design-systems`; each `Depends(get_current_user)`, redirect to `/` when the switch is off), `app/web/templates/_app_rail.html:545` (entry `Publications` → `/publications`, id `nav-publications`, after Library), `app/web/static/js/chat.js` (Files panel: "Publish" action next to "Save to Library" for `.html/.htm/.md/.markdown`, calling `POST /api/chat/sessions/{chat_id}/files/publish`, toast with the link), `app/web/templates/library_file_detail.html` (Publish button → `POST /api/collections/{slug}/files/{file_id}/publish`), sharing dialog JS (level selector when `resource_type === "publication"`).
- Test: `tests/test_publications_web.py` (page renders, redirect when disabled, no "artifact" wording for publications), `tests/test_design_system_contract.py` stays green.

**Interfaces:**
- `/publications` context: `publications` (list from `GET /api/publications` via the service directly, not HTTP), `design_systems_count`, `external_access`, `host`; toolbar buttons "New publication" (modal: upload `.html`/`.md` or paste Markdown; title; visibility; design system) and tab "Design systems".
- `/publications/{id}` context: `pub`, `level`, `versions`, `proposals` (with `outdated`), `threads_open`, `grants`, `invitations`, `urls`; actions rendered by level per spec §7; every state-changing action is a `fetch` to the Task 6 API with `credentials: "same-origin"` (Origin gate; no CSRF token needed); confirmations use the design-system dialog macro, never `confirm()`.

- [ ] **Step 1: Failing web tests**

```python
def test_publications_page_renders_and_uses_publication_noun(seeded_client, admin_token, monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": "hub.agnes.example.com", "external_access": "allow", "default_visibility": "instance", "reader_menu_default": True, "upload_grace_seconds": 900, "invitation_ttl_days": 90})
    r = seeded_client.get("/publications", headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200 and "Publications" in r.text
    assert "publication artifact" not in r.text.lower()


def test_publications_page_redirects_when_disabled(seeded_client, admin_token, monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": False, "host": ""})
    r = seeded_client.get("/publications", headers={"Authorization": f"Bearer {admin_token}"}, follow_redirects=False)
    assert r.status_code == 302
```

- [ ] **Step 2: Implement pages (extend `base_page.html`, `_chrome_ctx`), rail, Publish actions; run; commit**

Run: `.venv/bin/python -m pytest tests/test_publications_web.py tests/test_design_system_contract.py tests/test_ui_layout_theme.py -q` → pass.

```bash
git add app/web/templates/publications.html app/web/templates/publication_detail.html app/web/templates/publications_design_systems.html app/web/static/js/publications.js app/web/router.py app/web/templates/_app_rail.html app/web/static/js/chat.js app/web/templates/library_file_detail.html tests/test_publications_web.py
git commit -m "feat(publications): Publications web section, detail page, Publish actions"
```

---

### Task 12: Infrastructure, docs, C4, e2e harness, changelog fragment

**Files:**
- Modify: `infra/modules/customer-instance/main.tf` (+ `variables.tf`, `outputs.tf`): `google_storage_bucket.publications` per instance (`uniform_bucket_level_access = true`, `versioning { enabled = true }`, `soft_delete_policy { retention_duration_seconds = 2592000 }`, lifecycle rule deleting noncurrent versions after 30 days), `google_storage_hmac_key.publications` for `google_service_account.vm`, `google_secret_manager_secret` + version for the secret key, IAM `roles/storage.objectAdmin` on that bucket only, DNS record `hub.<instance host>` under the existing wildcard when `var.publications_host != ""`, `runtime_secret_env` entries `AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY` / `_SECRET_KEY`.
- Create: `docs/publications.md` (operator + user guide: enable, host/DNS, bucket, GCS S3-interop endpoint, limits, sharing levels, guests, design systems, CLI/MCP cheat sheet, security model summary, GC/usage).
- Modify: `docs/DEPLOYMENT.md` (Publications section pointing to `docs/publications.md`), `docs/README.md` (index), `ARCHITECTURE.md` (Publications paragraph), `docs/c4/l2/containers.dsl` (`apiPublications = component "Publications API + reader host" …` inside `api`; `wkPublicationsGc` inside `worker`), `docs/c4/l3/api.dsl` (`apiPublications -> objectStore "Streams publication blobs; presigns downloads" "S3"`, `apiPublications -> appState "publications tables"`), `docs/c4/l3/worker.dsl` (`wkPublicationsGc -> objectStore "Drains deletion outbox, reconciles"`), re-render via `scripts/dev/render_c4.sh`, commit the SVGs.
- Create: `tests/e2e/publications/docker-compose.yml` (SeaweedFS S3 gateway + Postgres + app with `AGNES_PUBLICATIONS_*` env), `tests/e2e/publications/test_publications_e2e.py` (Playwright: publish Markdown via API, open on the host, script in publication A cannot read B, service worker registration fails, review select-to-comment with a guest fragment, forged-selection rejected, handoff round trip), gated by `AGNES_E2E_PUBLICATIONS=1`.
- Create: `changelog.d/publications.md`.
- Test: `tests/test_c4_model.py`, `tests/test_changelog_integrity.py`, `scripts/validate_c4.py`.

- [ ] **Step 1: Terraform and docs**

Write the Terraform resources; `terraform validate` in the module directory. Write `docs/publications.md` with these headings: Overview · Enabling (host, DNS, TLS, bucket, GCS S3-interop `https://storage.googleapis.com` + HMAC key) · Visibility and sharing (levels, external access switch, guests) · Versions, proposals, review · Design systems · Agents (MCP tools, CLI, `/context`, `/llms.txt`, skill) · Security model (sandbox CSP, handoff, unlock, never the main session cookie) · Limits and usage · Operations (GC, reconcile, usage endpoint, purge semantics).

- [ ] **Step 2: C4 model**

Add the components and relationships, run `scripts/validate_c4.py docs/c4/workspace.dsl`, then `scripts/dev/render_c4.sh`, embed nothing new (existing views `include *`), run `.venv/bin/python -m pytest tests/test_c4_model.py -q` → pass.

- [ ] **Step 3: e2e harness and changelog**

`changelog.d/publications.md`:

```markdown
### Added
- **Publications.** Publish a self-contained HTML or Markdown document from chat, the Library, the CLI (`agnes publish`) or an agent (MCP `publication_*` tools) to a stable link on a dedicated host (`publications.host`), with numbered versions, proposals and promotion, inline comments anchored to text, guest invitations, passwords, link rotation, draft/final, trash/restore/purge, Markdown export and versioned design systems. Blobs live in an S3-compatible bucket (`publications.object_store.*`, GCS supported), metadata in Postgres (PG-only). Off by default (`publications.enabled`); see `docs/publications.md`.
```

Run: `.venv/bin/python -m pytest tests/test_changelog_integrity.py -q`; then, with the compose harness up, `AGNES_E2E_PUBLICATIONS=1 .venv/bin/python -m pytest tests/e2e/publications -q`.

- [ ] **Step 4: Verification gates and commit**

Run `.venv/bin/python scripts/verify_syncmap.py`, then `.venv/bin/python -m pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`, then `--lane fast`. Fix anything red.

```bash
git add infra/modules/customer-instance docs/publications.md docs/DEPLOYMENT.md docs/README.md ARCHITECTURE.md docs/c4 docs/diagrams tests/e2e/publications changelog.d/publications.md
git commit -m "feat(publications): infra, docs, C4 model, e2e harness, changelog fragment"
```

---

## Task dependency graph (for `/agnes-build`)

```
T1 config/store ─┬─► T5 service ─┬─► T6 REST ─┬─► T9 CLI
T2 models/repos ─┤               │            ├─► T10 MCP
T3 access/audit ─┤               ├─► T7 host  ├─► T11 web
T4 pure modules ─┘               └─► T8 GC    └─► T12 infra/docs/C4/e2e
```

T1–T4 are independent (parallel worktrees). T5 needs all four. T6, T7, T8 need T5 and are independent of each other. T9, T10, T11 need T6 (T11 also T7 for reader URLs in copy). T12 last; the migration (T2) is integrated before any task that runs PG tests.

## Self-review notes

- Spec coverage: §4–§6 → T2, T5, T8; §7 → T3, T6; §8 → T7; §9 → T4 (builder), T7 (`/_static`); §10–§11 → T5, T6, T7; §12 → T4, T6, T7 (`/ds` pages); §13 → T6; §14 → T9; §15 → T10; §16 → T1 (limits), T5 (counters), T7 (slowapi), T6 (`usage`); §17 → T1, T3 (audit), T12 (infra); §18 → T8; §19 → T11; §20 → tests in every task + T12 e2e; §21 checklist → T7 tests + T12 e2e; §22 → the graph above.
- Deliberate deviations from the spec text, recorded here: proposals by guests are refused at the API (`author_guest_id` always null); the review helper posts to the review page's own origin only; `/raw?download=1` presigns, plain `/raw` streams (both byte-exact).
