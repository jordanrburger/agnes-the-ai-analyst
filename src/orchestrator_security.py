"""Allowlists and policy for the connector → orchestrator trust boundary.

The orchestrator reads `_remote_attach` rows that connectors write into their
`extract.duckdb`, then calls `INSTALL`, `LOAD`, and `ATTACH` based on those
values. Treating the connector as adversarial (compromised image, supply-chain,
malicious fork) means the orchestrator picks **what** can be installed and
**which** env vars can be referenced — not the connector.

A second allowlist lives here because its consumers share the structural
checks, but it gates a DIFFERENT consumer class and must never share
membership with the ATTACH set by accident: `_CONFIG_SECRET_ONLY_ENVS` /
`is_config_secret_env_allowed` — outbound config-driven secret resolution
(settings resolvers reading an env-var NAME from admin-writable connection
config). See that set's comment for the trust-boundary argument.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger(__name__)

# DuckDB extensions the orchestrator is willing to load on behalf of a
# connector. Built-in extensions go in `_BUILTIN_EXTENSIONS`; community
# extensions go in `_COMMUNITY_EXTENSIONS`. The two sets are disjoint and
# tell the install path whether to issue `INSTALL ... FROM community` or
# only `LOAD`.
_BUILTIN_EXTENSIONS: frozenset[str] = frozenset()  # none in current OSS
_COMMUNITY_EXTENSIONS: frozenset[str] = frozenset(
    {
        "keboola",
        "bigquery",
        # Unity Catalog ATTACH for Databricks `query_mode='remote'` rows.
        # `uc_catalog` reads table data through `delta`, so both must be
        # loadable or the ATTACH resolves nothing. Allowlisted, not enabled:
        # an extract only carries a `uc_catalog` _remote_attach row when the
        # operator set `data_source.databricks.attach_enabled`, so on every
        # other instance these two names are simply never requested.
        "uc_catalog",
        "delta",
        "snowflake",
    }
)

# Env vars whose values may be passed as the auth `TOKEN` in `ATTACH`. The
# default is intentionally tight — every name in the runtime env that is not
# on this list cannot be exfiltrated to a connector-controlled URL.
# Operators add deployment-specific names via AGNES_REMOTE_ATTACH_TOKEN_ENVS.
#
# DATA-SOURCE ATTACH TOKENS ONLY. A secret that is resolved by name from
# admin-writable config but never travels as an `ATTACH ... TOKEN` belongs in
# `_CONFIG_SECRET_ONLY_ENVS` below, NOT here — membership here makes a name a
# legal `token_env` on a connector-written `_remote_attach` row, i.e.
# exfiltratable to a connector-chosen host.
_DEFAULT_TOKEN_ENVS: frozenset[str] = frozenset(
    {
        "KBC_TOKEN",
        "KBC_STORAGE_TOKEN",
        "KEBOOLA_STORAGE_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS",  # path, not a secret value
        "DATABRICKS_TOKEN",  # workspace PAT for the Unity Catalog ATTACH
        "SNOWFLAKE_PASSWORD",  # Snowflake user password for the snowflake extension ATTACH
        "SNOWFLAKE_PRIVATE_KEY",  # Snowflake key-pair private key (may contain passphrase JSON)
    }
)

# Env var names resolvable ONLY through config-driven secret resolution —
# the settings resolvers (connectors/{sharepoint,snowflake}/settings.py,
# connectors/{databricks,keboola}/semantic_layer.py,
# app/api/admin_source_connections.py) where the NAME sits in admin-writable
# connection config and the value goes to that source's own client.
#
# Deliberately NOT part of `_DEFAULT_TOKEN_ENVS` above, and this set must
# NEVER be merged into it. `_DEFAULT_TOKEN_ENVS` feeds `get_allowed_token_
# envs()` / `is_token_env_allowed()`, which gate a SECOND, unrelated
# consumer: `token_env` on a connector-written `_remote_attach` row
# (src/orchestrator.py, src/db.py) — a value a CONNECTOR chooses, resolved
# and sent as an `ATTACH ... TOKEN` to a connector-chosen `url`
# (`is_attach_host_allowed` is default-open with no
# `AGNES_REMOTE_ATTACH_HOST_ALLOWLIST` configured). Listing a name here AND
# there would let a malicious/compromised connector's extract.duckdb declare
# a `_remote_attach` row with e.g. `token_env=SHAREPOINT_CERT_PRIVATE_KEY`
# and have the orchestrator exfiltrate the certificate private key to an
# attacker-controlled host on every query. Same consumer-class split the
# anonymization HMAC key got in PR #1715 (`_PRODUCER_KEY_ENVS`); ratchet:
# tests/test_config_secret_env_security.py.
#
# Operators add deployment-specific names via AGNES_CONFIG_SECRET_ENVS
# (REPLACES this set, same semantics as the other overrides). Data-source
# tokens that legitimately serve BOTH classes (KBC_*/SNOWFLAKE_PASSWORD/...)
# stay in `_DEFAULT_TOKEN_ENVS`; `get_allowed_config_secret_envs()` unions
# them in, so they are never listed twice.
_CONFIG_SECRET_ONLY_ENVS: frozenset[str] = frozenset(
    {
        # PEM cert+key for a SharePoint app registration's certificate
        # credential — the default and only universal method (legacy
        # SharePoint REST app-only refuses client secrets; Microsoft Graph
        # accepts both) (connectors.sharepoint.settings).
        "SHAREPOINT_CERT_PRIVATE_KEY",
        # Entra client secret for auth_method="client_secret" connections —
        # covers the Graph-only calls Agnes itself makes
        # (connectors.sharepoint.settings).
        "SHAREPOINT_CLIENT_SECRET",
        # Decrypts SNOWFLAKE_PRIVATE_KEY locally before the ATTACH — never
        # sent as the TOKEN itself (connectors.snowflake.settings).
        "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
    }
)

# Env var NAME for the anonymize-in-front pipeline's per-instance HMAC key
# (design spec §9.2 — PERSON_<hmac(key, ...)> etc., never a fixed marker),
# resolved by ``app.worker.kinds._resolve_anonymization_key`` and used ONLY
# by the built-in extraction pipeline's anonymize pass. (It was once
# forwarded to an external producer subprocess; that mode is gone, but the
# trust-boundary argument below is about the key itself and is unchanged.)
#
# Deliberately NOT part of `_DEFAULT_TOKEN_ENVS` above, and this set must
# NEVER be merged into it. `_DEFAULT_TOKEN_ENVS` feeds `get_allowed_token_
# envs()` / `is_token_env_allowed()`, which gate a SECOND, unrelated
# consumer: `token_env` on a connector-written `_remote_attach` row
# (src/orchestrator.py, src/db.py) — a value a connector chooses, resolved
# and sent as an `ATTACH ... TOKEN` to a connector-chosen `url`
# (`is_attach_host_allowed` is default-open with no `AGNES_REMOTE_ATTACH_
# HOST_ALLOWLIST` configured). Listing this key there would let a
# malicious/compromised connector's extract.duckdb declare a
# `_remote_attach` row with `token_env=AGNES_ANONYMIZATION_HMAC_KEY` and
# have the orchestrator exfiltrate the real key value to an
# attacker-controlled host. Keeping this a separate, narrower allowlist
# means the outbound producer-key resolution and the inbound
# connector-ATTACH trust boundary can never share membership by accident.
_PRODUCER_KEY_ENVS: frozenset[str] = frozenset({"AGNES_ANONYMIZATION_HMAC_KEY"})

# Env var NAME holding the bearer token for a SELF-HOSTED entity-detection
# endpoint (`extraction.anonymization.llm.api_key_env`, resolved by
# `src.anonymization_ner.build_detector_client`).
#
# A FOURTH consumer class, and — for the same reason the three above are
# separate — deliberately its own rule. `extraction` is an admin-writable
# server-config section (`app/api/admin.py::_STATIC_EDITABLE_SECTIONS`), so
# the NAME here is attacker-reachable by anyone who can reach the admin
# config editor. Unguarded, `api_key_env: AGNES_VAULT_KEY` (or
# `AGNES_ANONYMIZATION_HMAC_KEY`, or a SharePoint certificate) would be read
# and sent as an `Authorization: Bearer` header to the configured endpoint.
# Membership never overlaps `_PRODUCER_KEY_ENVS` or the connector-ATTACH
# token envs: the HMAC key must never be reachable as an LLM bearer token,
# and this token must never be usable as a `_remote_attach` `token_env`.
#: Structural rule rather than a one-element set: an allowlist whose only
#: member is the default name makes `api_key_env` a knob with exactly one
#: legal value, which is a knob in name only. A deployment that runs two
#: endpoints, or names its secret per environment, needs room — but only
#: inside a namespace that cannot reach another trust class. `AGNES_VAULT_KEY`,
#: `AGNES_ANONYMIZATION_HMAC_KEY` and every connector credential are outside
#: it by construction, which is the property that matters.
_ANONYMIZATION_LLM_KEY_ENV_PREFIX = "AGNES_ANONYMIZATION_LLM_"

# Where that bearer token — and, far more sensitively, every PRE-anonymization
# document — may be sent. `extraction.anonymization.llm.base_url` is
# admin-writable config, so this is the same credential-egress shape as the
# connector `_remote_attach` url that audit F10/F11 closed, with a worse
# payload: the LLM tier streams the raw document text, names and account
# numbers included, to whatever host the URL names.
#
# UNLIKE `is_attach_host_allowed`, this list is DEFAULT-CLOSED. That function
# is default-open for backward compatibility with deployments that predate
# it; a self-hosted detector endpoint is new surface with no installed base,
# so the safe default costs an operator one env var and closes the hole for
# everyone who never reads this file. An unset allowlist does not disable the
# check — it refuses every custom `base_url`.
_ANONYMIZATION_LLM_HOST_ALLOWLIST_ENV = "AGNES_ANONYMIZATION_LLM_HOST_ALLOWLIST"

# ── ai.base_url: the server-side LLM endpoint ────────────────────────────
#
# A SIXTH consumer class. `ai.api_key` — in the shipped configuration a
# `${ANTHROPIC_API_KEY}` / `${LLM_API_KEY}` reference resolved from the
# operator's environment — is sent as the bearer token of whatever host
# `ai.base_url` names when `ai.provider` is `openai_compat`
# (`connectors/llm/factory.py`). Both leaves live in the `ai` section, which
# `POST /api/admin/server-config` accepts (`_STATIC_EDITABLE_SECTIONS`), so
# an admin who can reach the config editor can point the endpoint at a host
# they control and collect a credential the settings form, the audit diff and
# the config export all show only as `${ANTHROPIC_API_KEY}` (#2515).
#
# `ai.base_url` is deliberately absent from `app/api/admin.py`'s
# `_URL_BEARING_FIELDS`: a LiteLLM or vLLM proxy legitimately runs on a
# private network, so the private/reserved-range SSRF check would refuse the
# real deployments and would not stop a public attacker host anyway. WHERE the
# credential may go is a different question from whether the address is
# private, and this allowlist is the one that answers it.
#
# DEFAULT-CLOSED, like `_ANONYMIZATION_LLM_HOST_ALLOWLIST_ENV` and unlike
# `is_attach_host_allowed`. The installed base is what decides that: the
# shipped `ai.provider` default is `anthropic`, where `base_url` is ignored
# outright, so an unset allowlist refuses nothing that any default-configured
# instance does — only an instance somebody deliberately pointed at a
# self-hosted or proxied endpoint has to name that endpoint here, once. A
# default-open list with a startup warning would instead protect nobody who
# never reads this file, which is the state `AGNES_REMOTE_ATTACH_HOST_
# ALLOWLIST` is in and the reason it is not the model followed here.
_LLM_BASE_URL_HOST_ALLOWLIST_ENV = "AGNES_LLM_BASE_URL_HOST_ALLOWLIST"

# Names must additionally match this regex (defense against weird input).
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")

# Security audit F10/F11: the `url` in a connector-written `_remote_attach` row
# is untrusted. The extension + token_env allowlists constrain WHICH secret is
# sent but not WHERE — a malicious connector can point `url` at
# `https://attacker.example` and the orchestrator would ship the allowlisted
# credential there via `ATTACH ... TOKEN '<real token>'`. Operators pin the set
# of hosts a credential may be sent to via this env var (CSV of host[:port]).
_ATTACH_HOST_ALLOWLIST_ENV = "AGNES_REMOTE_ATTACH_HOST_ALLOWLIST"


def _parse_csv_env(name: str) -> set[str]:
    """Parse a comma-separated env var into a stripped set of non-empty tokens."""
    return set(_parse_csv_env_ordered(name))


def _parse_csv_env_ordered(name: str) -> list[str]:
    """As :func:`_parse_csv_env`, but keeping the order the operator wrote and
    every repeat.

    Membership allowlists do not care — a set is the right shape for "is this
    name/host on the list". A MAPPING built from the same syntax does:
    collapsing to a set first throws away the fact that a key was given twice,
    and then the last write wins in whatever order the set happens to iterate,
    which Python randomizes per process. Two service roles booted from one
    identical configuration could pin different endpoints (Devin Review on PR
    #2636). :func:`get_config_endpoint_locks` parses from here so it can see
    the duplicate and refuse it.
    """
    raw = os.environ.get(name, "")
    return [t.strip() for t in raw.split(",") if t.strip()]


def get_allowed_extensions() -> dict[str, set[str]]:
    """Return the effective extension allowlist as a dict of {kind: set}.

    `kind` is "builtin" or "community" — the install path needs to know
    which to use. Operator override AGNES_REMOTE_ATTACH_EXTENSIONS replaces
    the default community set; built-ins are not configurable from env (a
    typo there would silently disable a working integration with no clear
    failure mode, and built-ins do not pose a supply-chain risk).
    """
    override = _parse_csv_env("AGNES_REMOTE_ATTACH_EXTENSIONS")
    community = override if override else set(_COMMUNITY_EXTENSIONS)
    return {"builtin": set(_BUILTIN_EXTENSIONS), "community": community}


def is_extension_allowed(extension: str) -> bool:
    allow = get_allowed_extensions()
    return extension in allow["builtin"] or extension in allow["community"]


def is_builtin_extension(extension: str) -> bool:
    return extension in get_allowed_extensions()["builtin"]


def get_allowed_token_envs() -> set[str]:
    """Return the effective token-env allowlist — the INBOUND connector-ATTACH
    boundary (``is_token_env_allowed`` / ``src/orchestrator.py`` /
    ``src/db.py``).

    Operator override AGNES_REMOTE_ATTACH_TOKEN_ENVS *replaces* the default
    set (so an operator can shrink it as well as expand it). The startup
    code logs the effective set so a typo is visible.

    Defense-in-depth: every :data:`_CONFIG_SECRET_ONLY_ENVS` and
    :data:`_PRODUCER_KEY_ENVS` member is ALWAYS subtracted back out, even
    from the override. Neither is ever a legitimate ``_remote_attach.
    token_env`` value, so an operator listing one in
    ``AGNES_REMOTE_ATTACH_TOKEN_ENVS`` (typo, or a misguided attempt to "add"
    a name to the effective set — the override REPLACES, it does not add)
    must not resurrect the exact exfiltration path the consumer-class split
    exists to close.
    """
    override = _parse_csv_env("AGNES_REMOTE_ATTACH_TOKEN_ENVS")
    base = override if override else set(_DEFAULT_TOKEN_ENVS)
    other_boundaries = _CONFIG_SECRET_ONLY_ENVS | _PRODUCER_KEY_ENVS
    blocked = base & other_boundaries
    if blocked:
        logger.warning(
            "remote_attach: ignoring name(s) %s from the effective token-env "
            "allowlist — these belong to a different consumer class "
            "(config-resolution-only secret or the anonymization producer "
            "key) and can never legitimately be a connector _remote_attach "
            "token_env",
            sorted(blocked),
        )
    return base - other_boundaries


def is_token_env_allowed(token_env: str) -> bool:
    """Return True if ``token_env`` may be read and passed as a TOKEN.

    Two checks: structural (`^[A-Z][A-Z0-9_]{0,63}$`) and membership in the
    allowlist. The structural check refuses things that aren't a valid env
    var name regardless of allowlist contents.
    """
    if not isinstance(token_env, str) or not _ENV_NAME_RE.match(token_env):
        return False
    return token_env in get_allowed_token_envs()


def get_allowed_config_secret_envs() -> set[str]:
    """Return the effective config-resolution secret allowlist.

    The union of the config-only names (AGNES_CONFIG_SECRET_ENVS override, or
    :data:`_CONFIG_SECRET_ONLY_ENVS`) and the effective connector-ATTACH set
    (:func:`get_allowed_token_envs`, override and all) — the settings
    resolvers legitimately read the same data-source tokens the ATTACH
    boundary allows. The union is one-directional by construction: nothing
    here ever feeds back into :func:`get_allowed_token_envs`.
    """
    override = _parse_csv_env("AGNES_CONFIG_SECRET_ENVS")
    config_only = override if override else set(_CONFIG_SECRET_ONLY_ENVS)
    return config_only | get_allowed_token_envs()


def is_config_secret_env_allowed(name: str) -> bool:
    """Return True if ``name`` may be resolved by a config-driven settings
    resolver (an env-var NAME taken from admin-writable connection config /
    instance yaml, value handed to that source's own client).

    Same two checks as :func:`is_token_env_allowed` (structural regex, then
    membership) but against :func:`get_allowed_config_secret_envs`. Do not
    use this function for the connector-ATTACH ``token_env`` gate — that
    boundary must stay on :func:`is_token_env_allowed`, which can never see
    the config-only secrets; see :data:`_CONFIG_SECRET_ONLY_ENVS` for why.
    """
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        return False
    return name in get_allowed_config_secret_envs()


def is_producer_key_env_allowed(name: str) -> bool:
    """Return True if ``name`` may be read and forwarded to an EXTERNAL
    producer subprocess's child environment (currently: the anonymize-in-
    front pipeline's HMAC key, ``app.worker.kinds._resolve_anonymization_
    key``).

    Same two checks as :func:`is_token_env_allowed` (structural regex, then
    membership) but against :data:`_PRODUCER_KEY_ENVS` — a SEPARATE, narrower
    set from :data:`_DEFAULT_TOKEN_ENVS`. Do not use this function for the
    connector-ATTACH `token_env` gate, and do not use `is_token_env_allowed`
    for producer-key resolution — see `_PRODUCER_KEY_ENVS`'s docstring for
    why the two must never share membership.
    """
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        return False
    return name in _PRODUCER_KEY_ENVS


def is_anonymization_llm_key_env_allowed(name: str) -> bool:
    """Return True if ``name`` may be read and sent as the bearer token of a
    self-hosted entity-detection endpoint
    (``extraction.anonymization.llm.api_key_env``).

    Same two checks as the siblings (structural regex, then membership) but
    against :data:`_ANONYMIZATION_LLM_KEY_ENVS`. Do not reuse
    :func:`is_producer_key_env_allowed` here and do not reuse this for the
    HMAC key: the whole point of the split is that a config value an admin
    can type must not be able to name a secret from another trust class.
    """
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        return False
    # A bare prefix match would accept the prefix itself; require something
    # after it so the name identifies a variable rather than the namespace.
    return name.startswith(_ANONYMIZATION_LLM_KEY_ENV_PREFIX) and len(name) > len(
        _ANONYMIZATION_LLM_KEY_ENV_PREFIX
    )


def is_anonymization_llm_host_allowed(url: str) -> bool:
    """Return True if pre-anonymization document text (and the endpoint's
    bearer token) may be sent to ``url``.

    DEFAULT-CLOSED, unlike :func:`is_attach_host_allowed`: an unset or empty
    :data:`_ANONYMIZATION_LLM_HOST_ALLOWLIST_ENV` allows NOTHING, so an
    operator who never configures it cannot be silently exfiltrating
    documents through an edited ``base_url``. See that constant's docstring
    for why this one does not inherit the sibling's backward-compatible
    default-open posture.

    Fail-closed on an unparseable host for the same reason as the sibling: a
    host we cannot extract is a host we cannot prove was approved.
    """
    return _host_in_allowlist(url, _ANONYMIZATION_LLM_HOST_ALLOWLIST_ENV)


def _host_in_allowlist(url: str, allowlist_env: str) -> bool:
    """Shared DEFAULT-CLOSED host match for the credential-egress allowlists
    whose env var is read fresh per call (``allowlist_env``).

    An unset or empty allowlist allows NOTHING — that is what default-closed
    means here, and the two callers
    (:func:`is_anonymization_llm_host_allowed`,
    :func:`is_llm_base_url_host_allowed`) both depend on it. The
    backward-compatible default-OPEN siblings
    (:func:`is_attach_host_allowed`, :func:`is_semantic_git_host_allowed`)
    deliberately do not route through here: they answer True on an empty
    allowlist, and folding the two postures into one function is exactly how
    a later edit flips one of them by accident.

    Three ways to match, and deliberately no fourth:

      1. exactly, ``h:8443`` vs an entry of ``h:8443``;
      2. a ported url against a BARE entry, ``h:8443`` vs ``h`` — the operator
         pinned a host and does not care which port;
      3. a url with NO explicit port against an entry carrying that scheme's
         DEFAULT port, ``https://h`` vs ``h:443``. :func:`_url_host` omits a
         default port (urlparse reports ``.port`` as None for ``https://h``),
         so without this an allowlist of ``h:443`` refuses the very endpoint
         it was written to permit.

    What is NOT done is stripping the port from the ENTRY side: an operator
    who wrote ``h:8443`` pinned that port, and letting ``h:9999`` in through
    the bare host would silently discard the pin.

    Fail-closed on an unparseable host: a host we cannot extract is a host we
    cannot prove was approved.
    """
    if not isinstance(url, str) or not url.strip():
        return False
    allow = {_split_host_port(h) for h in _parse_csv_env(allowlist_env)}
    allow.discard(("", ""))
    if not allow:
        return False
    raw_host = _url_host(url)
    if not raw_host:
        return False
    host, port = _split_host_port(raw_host)
    if not host:
        return False
    if (host, port) in allow or (host, "") in allow:
        return True
    if port:
        return False
    scheme = url.split("://", 1)[0].lower() if "://" in url else ""
    default_port = {"https": "443", "http": "80"}.get(scheme)
    return default_port is not None and (host, default_port) in allow


def is_llm_base_url_host_allowed(url: str) -> bool:
    """Return True if the resolved ``ai.api_key`` may be sent to ``url`` as the
    bearer token of an ``ai.provider: openai_compat`` endpoint (#2515).

    DEFAULT-CLOSED — an unset or empty
    :data:`_LLM_BASE_URL_HOST_ALLOWLIST_ENV` refuses every ``ai.base_url``.
    See that constant's docstring for why the installed base makes that the
    cheap default here and not for :func:`is_attach_host_allowed`.

    Checked at BOTH ends, on purpose: ``POST /api/admin/server-config``
    refuses a patch naming a host outside the list, so an admin sees the
    refusal while they are looking at the form, and
    ``connectors/llm/factory.py`` refuses to build the client, so an
    ``ai.base_url`` that arrived some other way (a hand-edited overlay, a
    restored backup, a static ``config/instance.yaml`` an operator wrote
    before setting the allowlist) never ships the key either. The write-side
    check alone would be a UI-level gate on a credential-egress boundary.
    """
    return _host_in_allowlist(url, _LLM_BASE_URL_HOST_ALLOWLIST_ENV)


def log_effective_policy() -> None:
    """Log the effective extension + token-env allowlists at INFO once.

    Called from app startup. Makes operator typos visible — if
    AGNES_REMOTE_ATTACH_EXTENSIONS=httpfs is set with the intent to ADD
    httpfs (but the override REPLACES the default), the operator sees
    'effective extension allowlist: {httpfs}' and notices keboola and
    bigquery are missing. Idempotent — safe to call multiple times.
    """
    ext = get_allowed_extensions()
    envs = get_allowed_token_envs()
    config_envs = get_allowed_config_secret_envs()
    overlay_refs = get_allowed_config_overlay_env_refs()
    has_ext_override = bool(_parse_csv_env("AGNES_REMOTE_ATTACH_EXTENSIONS"))
    has_env_override = bool(_parse_csv_env("AGNES_REMOTE_ATTACH_TOKEN_ENVS"))
    has_config_override = bool(_parse_csv_env("AGNES_CONFIG_SECRET_ENVS"))
    has_overlay_override = bool(_parse_csv_env("AGNES_CONFIG_OVERLAY_ENV_REFS"))
    logger.info(
        "remote_attach policy: extensions=%s (override=%s), token_envs=%s (override=%s), "
        "config_secret_envs=%s (override=%s), config_overlay_env_refs=%s (override=%s). "
        "Note: env-var overrides REPLACE the default — set both yours and the "
        "defaults if you want to add to them.",
        sorted(ext["community"] | ext["builtin"]),
        has_ext_override,
        sorted(envs),
        has_env_override,
        sorted(config_envs),
        has_config_override,
        sorted(f"{'.'.join(path)}={name}" for path, names in overlay_refs.items() for name in names),
        has_overlay_override,
    )
    # The two #2515 controls, logged beside the rest for the same reason: an
    # operator who set neither should be able to see that from the boot log
    # rather than from a refused save. Paths and hosts only — a pinned
    # endpoint is not a secret, and the LLM allowlist holds host names.
    llm_hosts = sorted(_parse_csv_env(_LLM_BASE_URL_HOST_ALLOWLIST_ENV))
    locks = get_config_endpoint_locks()
    logger.info(
        "credential-endpoint policy: llm_base_url_hosts=%s (DEFAULT-CLOSED — unset "
        "refuses every ai.base_url, which only affects ai.provider='openai_compat'), "
        "pinned_endpoints=%s (unset leaves the field editable, as before).",
        llm_hosts,
        sorted(".".join(path) for path in locks),
    )


def attach_host_allowlist_configured() -> bool:
    """True iff an operator has configured the ATTACH host allowlist."""
    return bool(_parse_csv_env(_ATTACH_HOST_ALLOWLIST_ENV))


def _url_host(url: str) -> str:
    """Return the lowercase ``host[:port]`` of ``url``, or "" if unparseable.

    An IPv6 literal comes back BRACKETED (``[2001:db8::1]:8443``), which is
    the only form that survives a round-trip through
    :func:`_split_host_port`. ``urlparse().hostname`` strips the brackets, so
    an unbracketed return made ``2001:db8::1:8443`` — a string whose first
    colon belongs to the address, not to a port, which every host/port split
    in this module then got wrong (Devin Review on PR #2636).
    """
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url if "://" in url else f"//{url}", scheme="")
        if not parsed.hostname:
            return ""
        host = parsed.hostname.lower()
        if ":" in host:  # IPv6 literal — urlparse hands it back unbracketed
            host = f"[{host}]"
        # `.port` is a PROPERTY that parses lazily and raises ValueError on a
        # non-numeric or out-of-range port ("h:notaport", "h:99999") — so it
        # belongs inside this boundary, not after it. Outside, a malformed URL
        # propagated the exception to every caller: a 500 from the admin
        # preview instead of its 502, and a crawl aborting before its
        # per-document fail-closed handling could run.
        return f"{host}:{parsed.port}" if parsed.port else host
    except Exception:  # noqa: BLE001 — unparseable is "no host", never a crash
        return ""


def _split_host_port(value: str) -> tuple[str, str]:
    """Split a ``host[:port]`` token into ``(host, port)``; ``port`` is "" when
    the token carries none.

    The one place this module decides where a host ends and a port begins, so
    an allowlist ENTRY an operator typed and the host extracted from a URL are
    read by the same rule. A naive ``split(":", 1)`` was wrong for every IPv6
    endpoint — it cut ``[2001:db8::1]:8443`` at the address's own first colon
    (Devin Review on PR #2636).

    Three shapes, in the order they are recognized:

      1. bracketed, ``[2001:db8::1]`` or ``[2001:db8::1]:8443`` — the
         unambiguous IPv6 form and what :func:`_url_host` emits;
      2. exactly one colon, ``h:8443`` — a host and its port;
      3. anything else, including a BARE IPv6 literal with several colons —
         all host, no port. An operator who writes ``2001:db8::1`` in an
         allowlist means the address, not ``2001`` on port ``db8::1``.

    The host is returned bracket-free and lowercased so the two sides compare
    as written: an entry of ``[2001:db8::1]`` and one of ``2001:db8::1`` are
    the same host, and both match a url on that address.
    """
    token = (value or "").strip().lower()
    if not token:
        return "", ""
    if token.startswith("["):
        closing = token.find("]")
        if closing == -1:  # unterminated bracket — not a host we can vouch for
            return "", ""
        host = token[1:closing]
        rest = token[closing + 1 :]
        if rest.startswith(":"):
            return host, rest[1:]
        return host, ""
    if token.count(":") == 1:
        host, _, port = token.partition(":")
        return host, port
    return token, ""


def is_attach_host_allowed(url: str) -> bool:
    """Return True if a credential may be paired into an ``ATTACH`` for ``url``.

    Security audit F10/F11. When ``AGNES_REMOTE_ATTACH_HOST_ALLOWLIST`` is set,
    the URL's host (with or without an explicit ``:port``) must be a member —
    otherwise the orchestrator refuses to send the secret, closing the
    credential-exfiltration-to-attacker-host hole. When the env var is UNSET the
    function returns True for backward compatibility, but callers log a warning
    (the risk is visible and operators are steered to configure the allowlist).

    Fail-closed on an unparseable host is DELIBERATE: with an allowlist set, if
    we cannot extract a host we cannot prove the credential is going somewhere
    approved, so we refuse rather than send it blind. The credentialed ATTACH
    branch that calls this only handles ``token_env``-based secrets — in the
    shipped connectors that is the Keboola Storage URL, a standard
    ``https://connection.<region>.gcp.keboola.com`` that parses cleanly (BigQuery
    uses the metadata path with ``token_env=''`` and never reaches here). A
    connector whose credentialed ``url`` is a non-URL connection string would be
    refused only when an operator has opted into strict host pinning; that is the
    correct trade-off for a security control (and the caller logs the refused
    url so the operator can act).
    """
    allow = {_split_host_port(h) for h in _parse_csv_env(_ATTACH_HOST_ALLOWLIST_ENV)}
    allow.discard(("", ""))
    if not allow:
        return True
    raw_host = _url_host(url)
    if not raw_host:
        return False
    # Accept a bare-host allowlist entry matching a host[:port] url and vice
    # versa. Split through `_split_host_port` rather than at the first colon,
    # so a bracketed IPv6 endpoint an operator allowlisted actually matches
    # (Devin Review on PR #2636 found this on the sibling below; it was the
    # same one-line bug in all three matchers).
    host, port = _split_host_port(raw_host)
    if not host:
        return False
    return (host, port) in allow or (host, "") in allow


# ── Semantic-layer git sources ───────────────────────────────────────────
#
# A THIRD consumer class, and deliberately its own pair of allowlists.
#
# A `kind='git'` semantic source carries an admin-writable `config.repo_url`
# and `config.token_env`; `src/semantic/transports.py` reads that env var and
# hands the value to `src.marketplace._run_git`, whose credential helper is
# scoped to whatever host the URL names. Unguarded, two API calls (create a
# source pointing at an attacker host with `token_env=<any server secret>`,
# then sync it) exfiltrate that secret — the same shape as the connector
# `_remote_attach` hole F10/F11 closed, through a different door. The eight
# MCP tools added in #1707 put that door within reach of an agent, which is
# what made it urgent, but the hole was reachable over REST and the CLI all
# along and the fix belongs at the transport, not at any one caller.
#
# Why NOT reuse `_ATTACH_HOST_ALLOWLIST_ENV` / `_DEFAULT_TOKEN_ENVS`: this
# module's central discipline is that consumer classes never share membership
# by accident (see `_CONFIG_SECRET_ONLY_ENVS`, `_PRODUCER_KEY_ENVS`). An
# operator's ATTACH allowlist means "DuckDB endpoints a connector may ship a
# token to"; folding git remotes into it would silently authorize clones to
# those hosts AND break every git source on an instance that pinned them. A
# Keboola storage token or a Databricks PAT is likewise never a git
# credential, so the ATTACH token set is subtracted out below rather than
# reused.
_SEMANTIC_GIT_HOST_ALLOWLIST_ENV = "AGNES_SEMANTIC_GIT_HOST_ALLOWLIST"

#: Env vars whose value may be handed to git as a clone credential. Unlike
#: the host allowlist, this one is default-CLOSED: naming which secret may be
#: read costs an operator one env var, and defaulting it open is exactly the
#: finding. Conventional git-credential names only — anything else is a
#: deployment's own and goes in the override.
#:
#: Operators REPLACE this set via AGNES_SEMANTIC_GIT_TOKEN_ENVS (same
#: semantics as every other override here — it does not add).
_DEFAULT_SEMANTIC_GIT_TOKEN_ENVS: frozenset[str] = frozenset(
    {
        "AGNES_SEMANTIC_GIT_TOKEN",
        "GIT_TOKEN",
        "GITHUB_TOKEN",
        "GITLAB_TOKEN",
        "BITBUCKET_TOKEN",
    }
)

#: URL schemes a semantic git source may name. `ext::` is the reason this is
#: an allowlist and not a denylist: git's ext transport runs its argument as a
#: shell command, so `repo_url` would be remote code execution rather than
#: mere egress. `file://` is refused too — a clone of a local path reads the
#: server's own filesystem into a document set.
_SEMANTIC_GIT_SCHEMES: frozenset[str] = frozenset({"https", "ssh", "git+ssh"})


def semantic_git_host_allowlist_configured() -> bool:
    """True iff an operator has pinned the hosts semantic git sources may reach."""
    return bool(_parse_csv_env(_SEMANTIC_GIT_HOST_ALLOWLIST_ENV))


def is_semantic_git_host_allowed(url: str) -> bool:
    """Return True if a semantic source may clone — with a credential — from ``url``.

    Sibling of :func:`is_attach_host_allowed`, same mechanism and same
    default-open-with-a-warning contract (an instance that has configured
    nothing keeps working, and the caller logs that it is unpinned), against
    its own env var. Fail-closed on an unparseable host once an allowlist IS
    set, for the same reason: we cannot prove the credential is going
    somewhere approved.
    """
    allow = {_split_host_port(h) for h in _parse_csv_env(_SEMANTIC_GIT_HOST_ALLOWLIST_ENV)}
    allow.discard(("", ""))
    if not allow:
        return True
    raw_host = _url_host(url)
    if not raw_host:
        return False
    host, port = _split_host_port(raw_host)
    if not host:
        return False
    return (host, port) in allow or (host, "") in allow


def get_allowed_semantic_git_token_envs() -> set[str]:
    """Return the effective semantic-git credential env allowlist.

    Override AGNES_SEMANTIC_GIT_TOKEN_ENVS *replaces*
    :data:`_DEFAULT_SEMANTIC_GIT_TOKEN_ENVS`. Every other boundary's names are
    always subtracted back out, override included: an ATTACH data-source
    token, a config-resolution-only secret and the anonymization producer key
    are none of them git credentials, and letting one through here would
    rebuild the cross-class exfiltration path the splits exist to prevent.
    """
    override = _parse_csv_env("AGNES_SEMANTIC_GIT_TOKEN_ENVS")
    base = override if override else set(_DEFAULT_SEMANTIC_GIT_TOKEN_ENVS)
    other_boundaries = set(_DEFAULT_TOKEN_ENVS) | _CONFIG_SECRET_ONLY_ENVS | _PRODUCER_KEY_ENVS
    blocked = base & other_boundaries
    if blocked:
        logger.warning(
            "semantic git: ignoring name(s) %s from the effective credential allowlist — "
            "these belong to another consumer class (connector ATTACH token, config-resolution "
            "secret, or the anonymization producer key) and are never a git credential",
            sorted(blocked),
        )
    return base - other_boundaries


def is_semantic_git_token_env_allowed(name: str) -> bool:
    """Return True if ``name`` may be read and handed to git as a credential.

    Same two checks as :func:`is_token_env_allowed` — structural regex, then
    membership — against :func:`get_allowed_semantic_git_token_envs`.
    """
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        return False
    return name in get_allowed_semantic_git_token_envs()


def semantic_git_scheme_refusal(url: str) -> str:
    """Why ``url`` is not a usable semantic-source repository URL, or "".

    Separate from the host allowlist because it is not operator-configurable:
    no deployment has a legitimate `ext::`-transport semantic source, and that
    scheme is command execution rather than a fetch.
    """
    from urllib.parse import urlparse

    if not isinstance(url, str) or not url.strip():
        return "config.repo_url is required for a git semantic source"
    raw = url.strip()
    try:
        scheme = urlparse(raw).scheme.lower()
    except Exception:  # noqa: BLE001 — an unparseable URL is a refusal, not a crash
        return f"config.repo_url {raw!r} is not a parseable URL"
    if not scheme:
        # `git@host:org/repo` — scp-like syntax, no scheme, and git treats it
        # as SSH. Accepted, but only in that exact shape; anything else with
        # no scheme is a local path.
        if re.match(r"^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:", raw):
            return ""
        return (
            f"config.repo_url {raw!r} names no URL scheme — a semantic git source must be "
            f"one of: {', '.join(sorted(_SEMANTIC_GIT_SCHEMES))} (or git@host:org/repo)"
        )
    if scheme not in _SEMANTIC_GIT_SCHEMES:
        return (
            f"config.repo_url scheme {scheme!r} is not allowed for a semantic git source "
            f"(allowed: {', '.join(sorted(_SEMANTIC_GIT_SCHEMES))}). Schemes like 'ext' run a "
            "command rather than fetching a repository, and 'file' would read the server's "
            "own filesystem."
        )
    return ""


# ── Admin-writable instance.yaml overlay references ──────────────────────
#
# A FIFTH consumer class: a `${VAR}` written into the writable overlay
# (`STATE_DIR/instance.yaml`, edited through `/api/admin/server-config`) is
# substituted with that variable's value by
# `app.config_env_refs.resolve_overlay_env_refs`, and only in a credential
# field. The static `CONFIG_DIR/instance.yaml` is operator-authored and keeps
# resolving every reference.
#
#: The env vars each overlay field may reference, keyed by the field's key
#: path. Bound per field, never global: the same admin chooses where some of
#: these fields are sent (`ai.base_url`, `auth.keboola.oauth_host`).
#: Default-CLOSED to what Agnes itself writes into the overlay or recommends
#: there: the LLM key `/api/admin/configure` seeds into `ai.api_key` (plus the
#: documented OpenRouter variant and the legacy `ai.anthropic_api_key`) and
#: the `auth.keboola.client_secret` hint.
#:
#: Operators REPLACE these bindings via AGNES_CONFIG_OVERLAY_ENV_REFS, a
#: comma-separated list of `<dotted.key.path>=<ENV_VAR>` entries (same
#: semantics as every other override here — it does not add).
_DEFAULT_CONFIG_OVERLAY_ENV_REFS: dict[tuple[str, ...], frozenset[str]] = {
    ("ai", "api_key"): frozenset({"ANTHROPIC_API_KEY", "LLM_API_KEY", "OPENROUTER_API_KEY"}),
    ("ai", "anthropic_api_key"): frozenset({"ANTHROPIC_API_KEY"}),
    ("auth", "keboola", "client_secret"): frozenset({"KEBOOLA_OAUTH_CLIENT_SECRET"}),
}


def get_allowed_config_overlay_env_refs() -> dict[tuple[str, ...], set[str]]:
    """Return ``{key path: env var names}`` a `${VAR}` in the instance.yaml
    overlay may resolve.

    Override AGNES_CONFIG_OVERLAY_ENV_REFS (``ai.api_key=MY_KEY,...``)
    *replaces* :data:`_DEFAULT_CONFIG_OVERLAY_ENV_REFS`; a malformed entry is
    ignored with a warning that reports only how many were dropped, since an
    entry may hold a pasted value. A name another boundary allows — by its
    default or by its operator's override — is always subtracted: a connector
    ATTACH token, a config-resolution secret, the anonymization producer key
    or LLM token, and a semantic git credential must never reach a consumer
    through an admin-edited config field.
    """
    entries = _parse_csv_env("AGNES_CONFIG_OVERLAY_ENV_REFS")
    bindings: dict[tuple[str, ...], set[str]] = {}
    if entries:
        malformed = 0
        for entry in entries:
            dotted, _, name = entry.partition("=")
            path = tuple(part.strip() for part in dotted.split("."))
            name = name.strip()
            if len(path) < 2 or not all(path) or not _ENV_NAME_RE.match(name):
                malformed += 1
                continue
            bindings.setdefault(path, set()).add(name)
        if malformed:
            logger.warning(
                "AGNES_CONFIG_OVERLAY_ENV_REFS: ignoring %d malformed entr%s — expected <dotted.key.path>=<ENV_VAR>",
                malformed,
                "y" if malformed == 1 else "ies",
            )
    else:
        bindings = {path: set(names) for path, names in _DEFAULT_CONFIG_OVERLAY_ENV_REFS.items()}

    other_boundaries = (
        set(_DEFAULT_TOKEN_ENVS)
        | _CONFIG_SECRET_ONLY_ENVS
        | _PRODUCER_KEY_ENVS
        | set(_DEFAULT_SEMANTIC_GIT_TOKEN_ENVS)
        | get_allowed_token_envs()
        | get_allowed_config_secret_envs()
        | get_allowed_semantic_git_token_envs()
    )
    blocked = {
        name
        for names in bindings.values()
        for name in names
        if name in other_boundaries or name.startswith(_ANONYMIZATION_LLM_KEY_ENV_PREFIX)
    }
    if blocked:
        logger.warning(
            "instance.yaml overlay: ignoring name(s) %s from the effective env-reference bindings — "
            "these belong to another consumer class (connector ATTACH token, config-resolution secret, "
            "anonymization key, or git credential) and are never resolved from an admin-edited field",
            sorted(blocked),
        )
    return {path: names - blocked for path, names in bindings.items() if names - blocked}


def is_config_overlay_env_ref_allowed(path: tuple[str, ...], name: str) -> bool:
    """Return True if `${name}` may be resolved in the instance.yaml overlay
    field at ``path`` (its dict-key path, e.g. ``("ai", "api_key")``).

    Same two checks as :func:`is_token_env_allowed` — structural regex, then
    membership — against the names :func:`get_allowed_config_overlay_env_refs`
    binds to exactly that path.
    """
    if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
        return False
    return name in get_allowed_config_overlay_env_refs().get(tuple(path), set())


# ── Deployment-pinned credential endpoints ───────────────────────────────
#
# The other half of #2515. Three of the admin-editable URLs that receive a
# server-held credential are not a knob an admin should be turning at all —
# they are a fact about the deployment:
#
#   * `auth.keboola.stack_url` / `auth.keboola.oauth_host` — where the
#     `auth.keboola.client_secret` goes in the OAuth token exchange;
#   * `data_source.keboola.stack_url` — where the Storage token goes;
#   * `data_source.databricks.host` — where the workspace PAT goes.
#
# For these a host allowlist would be the wrong shape: the field has exactly
# one correct value per instance, the deployment already knows it, and an
# allowlist would still leave the field editable within the list. Pinning the
# value from the environment is both stricter and cheaper, and it reuses the
# env-lock mechanism the server-config editor already has for
# `extraction.*` (`_EXTRACTION_ENV_LOCKS` in `app/api/admin.py`), including
# its "Set by the deployment (Terraform)" read-only rendering.
#
# OPT-IN, and deliberately through a NEW env var rather than by reading the
# `KEBOOLA_STACK_URL` / `DATABRICKS_HOST` names that already exist in some
# deployments: locking on an existing, already-set variable would flip every
# such instance's field to read-only on upgrade, as a side effect of a
# variable that was never a lock. An operator opts in per field, by naming it
# here, and until they do the behaviour is exactly what it is today.
#
# Format: a comma-separated list of `<dotted.key.path>=<value>`, e.g.
#   AGNES_CONFIG_ENDPOINT_LOCKS="data_source.keboola.stack_url=https://connection.keboola.com"
# The value is the one in force: it is merged over the instance.yaml leaf
# (`app.instance_config.load_instance_config`) so every reader sees the
# pinned endpoint, and the editor refuses (409) a patch that touches the
# leaf. Pinning ONLY the write side would leave the config value in force
# while the panel claimed the deployment owned it.
_CONFIG_ENDPOINT_LOCKS_ENV = "AGNES_CONFIG_ENDPOINT_LOCKS"

#: Which config leaves may be pinned this way — a closed set, not any path an
#: operator types. The criterion for membership is the one this whole module
#: is organized around: the leaf names a host that a server-held credential is
#: SENT to. A leaf that merely carries a URL (`marketplace.curators_url`, a
#: public-facing `server.public_url`) is not on it, and adding one that does
#: carry a credential is a deliberate edit here, pinned by
#: `tests/test_credential_endpoint_egress.py`.
_LOCKABLE_ENDPOINT_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("auth", "keboola", "stack_url"),
        ("auth", "keboola", "oauth_host"),
        ("data_source", "keboola", "stack_url"),
        ("data_source", "databricks", "host"),
        ("support", "intake_url"),
        ("observability", "otlp", "endpoint"),
    }
)


#: The same credential endpoint, addressed the other way. A pin names an
#: `instance.yaml` leaf, but since the connection registry the runtime reads
#: several of those endpoints from an admin-editable `source_connections` ROW
#: instead — `resolve_databricks_settings` is row-FIRST and touches
#: `instance.yaml` only when no row exists
#: (`connectors/databricks/semantic_layer.py`). A pin that governed only the
#: config leaf would therefore protect a field nothing reads on any instance
#: that has registered a connection, and the credential could still be
#: redirected by editing the row (Devin Review on PR #2636).
#:
#: So each lockable path that has a row equivalent declares it here, and both
#: ends honour it: `src/connection_specs.py` refuses to STORE a row whose
#: endpoint contradicts the pin, and `src/connection_resolver.py` overrides
#: the endpoint it RESOLVES, so a row written before the operator pinned the
#: field cannot keep sending the credential somewhere else.
#:
#: `auth.keboola.*` has no row equivalent — those leaves are auth config, not
#: a data-source connection — so it is deliberately absent rather than
#: missing.
_CONNECTION_ENDPOINT_FIELDS: dict[str, tuple[tuple[str, ...], str]] = {
    "keboola": (("data_source", "keboola", "stack_url"), "stack_url"),
    "databricks": (("data_source", "databricks", "host"), "host"),
}


def normalize_endpoint(url: str) -> str:
    """Canonical form of a credential-endpoint URL, for comparing a pin
    against a stored or supplied value (#2515).

    Both sides of every pin comparison go through here, because the two are
    not always the same text for the same destination: the Databricks client
    runs its host through ``validate_workspace_host``, which LOWERCASES the
    hostname, so a pin written ``https://DBC-X.cloud.databricks.com`` and a
    row storing that exact text passed the write check and were then refused
    by the constructor (Devin Review on PR #2647).

    Normalizes what genuinely does not distinguish an HTTPS destination —
    surrounding whitespace, scheme and host case (both case-insensitive per
    RFC 3986), an explicit default port, and trailing slashes. It does NOT
    touch the path, query or fragment: those are case-sensitive, and a pinned
    endpoint is a bare host anyway.

    Never raises: an unparseable value falls back to the stripped, trailing-
    slash-free original, so two equal strings still compare equal and the
    caller's fail-closed behaviour is unchanged.
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(raw if "://" in raw else f"//{raw}")
        host = (parts.hostname or "").lower()
        if not host:
            return raw.rstrip("/")
        if ":" in host:  # IPv6 literal — urlsplit hands it back unbracketed
            host = f"[{host}]"
        scheme = parts.scheme.lower()
        port = parts.port
        if port is not None and port == {"https": 443, "http": 80}.get(scheme):
            port = None
        netloc = host if port is None else f"{host}:{port}"
        return urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment)).rstrip("/")
    except Exception:  # noqa: BLE001 — an unparseable endpoint is compared as written
        return raw.rstrip("/")


def pinned_connection_endpoint(source_type: str) -> tuple[str, str] | None:
    """``(config field, pinned value)`` for ``source_type``'s connection rows,
    or ``None`` when that type's endpoint is not pinned (#2515).

    See :data:`_CONNECTION_ENDPOINT_FIELDS` for why a config-leaf pin has to
    reach the connection registry at all.
    """
    mapping = _CONNECTION_ENDPOINT_FIELDS.get(source_type)
    if mapping is None:
        return None
    path, field = mapping
    value = get_config_endpoint_locks().get(path)
    if not value:
        return None
    return field, value


def get_config_endpoint_locks() -> dict[tuple[str, ...], str]:
    """Return ``{key path: pinned value}`` from
    :data:`_CONFIG_ENDPOINT_LOCKS_ENV`.

    A malformed entry, or one naming a path outside
    :data:`_LOCKABLE_ENDPOINT_PATHS`, is dropped with a warning that names the
    path (a path is not a secret) — an operator who typos
    `data_source.keboola.stack_ur` must not get a silently unpinned field.
    Never raises: a broken value degrades to "nothing is pinned", which is the
    current behaviour rather than an outage.
    """
    locks: dict[tuple[str, ...], str] = {}
    malformed: list[str] = []
    conflicting: set[tuple[str, ...]] = set()
    for entry in _parse_csv_env_ordered(_CONFIG_ENDPOINT_LOCKS_ENV):
        dotted, sep, value = entry.partition("=")
        path = tuple(part.strip() for part in dotted.strip().split(".") if part.strip())
        value = value.strip()
        if not sep or not value or path not in _LOCKABLE_ENDPOINT_PATHS:
            malformed.append(dotted.strip() or entry)
            continue
        if path in locks and locks[path] != value:
            # Two different values for one endpoint is an operator error with
            # no safe reading. Picking either would make a credential's
            # destination depend on parse order, so the pin is withdrawn for
            # that path entirely: the field stays editable (the behaviour with
            # no lock at all), and the warning below says which path to fix.
            # A repeat of the SAME value is harmless and stays accepted.
            conflicting.add(path)
            continue
        locks[path] = value
    for path in conflicting:
        locks.pop(path, None)
    if malformed:
        logger.warning(
            "%s: ignoring entry/entries %s — each must be "
            "'<dotted.key.path>=<value>' naming one of the lockable credential "
            "endpoints %s; the field(s) stay editable",
            _CONFIG_ENDPOINT_LOCKS_ENV,
            sorted(malformed),
            sorted(".".join(p) for p in _LOCKABLE_ENDPOINT_PATHS),
        )
    if conflicting:
        logger.warning(
            "%s: %s given more than once with different values — the pin is "
            "withdrawn for those path(s) and the field(s) stay editable. Give "
            "each endpoint exactly one value.",
            _CONFIG_ENDPOINT_LOCKS_ENV,
            sorted(".".join(p) for p in conflicting),
        )
    return locks


def endpoint_pin_refusal(source_type: str, url: str) -> str:
    """Why this deployment may not send ``source_type``'s credential to
    ``url``, or "" (#2515).

    Enforced at the CLIENT CONSTRUCTOR of each pinnable connector — the one
    place an endpoint and a credential are finally paired to make a request.
    Three earlier placements were each wrong, and the progression is the
    argument for this one:

    * at ``src/connection_resolver`` only — ~30 call sites read a connection
      row straight from the repository and never pass through it;
    * rewriting the host in each repository's row decoder — that reached
      every reader, but the registry deliberately holds SEVERAL rows per
      type, so it retargeted a legitimate second stack's row at the pinned
      host and would have sent ITS token there;
    * refusing at a handful of credential-resolution sites — still a list of
      call sites, and the list was still incomplete: connection tests,
      discovery, preflights, chat tools and semantic sync each reach a stack
      by their own route (Devin Review on PR #2647, three rounds).

    A constructor cannot be bypassed by a caller, which is the property none
    of the three had. ``KeboolaClient``, ``KeboolaStorageClient`` and
    ``DatabricksStatementClient`` are the three; every one of the ~25
    construction sites, and any added later, is covered by construction.

    Host-level rather than row-level, deliberately: the question a credential
    destination poses is "may this deployment talk to this host", which needs
    no row and is the same question whether the URL came from a
    ``source_connections`` row, from ``instance.yaml``, or from an argument.

    The complementary half is ``src/connection_specs.py``, which refuses to
    STORE an off-pin row at all. This covers the row written BEFORE the
    operator pinned the field, and every non-row path besides.
    """
    try:
        pin = pinned_connection_endpoint(source_type)
        if pin is None:
            return ""
        _field, pinned = pin
        given = normalize_endpoint(url)
        if not given or given == normalize_endpoint(pinned):
            return ""
        return (
            f"refusing to send a {source_type} credential to {given!r}: this deployment pins "
            f"{'.'.join(_CONNECTION_ENDPOINT_FIELDS[source_type][0])} to {pinned!r} "
            f"({_CONFIG_ENDPOINT_LOCKS_ENV}). Update the connection or the config, or drop the "
            "lock on the deployment side."
        )
    except Exception:
        # Fail CLOSED: a policy we cannot evaluate is not a policy we can
        # claim this endpoint satisfies.
        logger.exception("could not evaluate the endpoint pin for %s", source_type)
        return "could not evaluate the deployment's endpoint pin; refusing to send the credential"


def assert_endpoint_pin_allows(source_type: str, url: str) -> None:
    """Raise :class:`ValueError` when :func:`endpoint_pin_refusal` refuses.

    The form the client constructors use — they already raise ``ValueError``
    for a missing url/token, so a refused endpoint fails the same way rather
    than returning a half-built client.
    """
    refusal = endpoint_pin_refusal(source_type, url)
    if refusal:
        raise ValueError(refusal)


def escape_sql_string_literal(value: str) -> str:
    """Double single-quotes for safe use inside DuckDB single-quoted literals.

    Mirrors `src/db.py:_attach_extracts` (line ~411) so the read-only query
    path and the orchestrator rebuild path use the same escape.
    """
    return value.replace("'", "''")


def resolve_remote_attach_token(token_env: str) -> str:
    """Resolve a remote-attach token from env, falling back to the vault.

    Environment variables remain authoritative. When the env var is unset,
    the named secret may have been stored through the admin UI's datasource
    secrets endpoint, so we fall back to ``app.datasource_secrets`` for
    allow-listed datasource secret names.
    """
    if not token_env:
        return ""
    value = os.environ.get(token_env, "")
    if value:
        return value
    try:
        from app.datasource_secrets import datasource_secret

        return datasource_secret(token_env) or ""
    except Exception:
        logger.debug("vault lookup failed for remote-attach token_env %s", token_env, exc_info=True)
        return ""
