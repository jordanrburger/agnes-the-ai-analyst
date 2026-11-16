from __future__ import annotations

import pytest

# ---------------------------------------------------------------------------
# Task D.1 — production JWT secret check
# ---------------------------------------------------------------------------


def test_chat_refuses_without_jwt_secret(monkeypatch):
    """chat.enabled=true with no JWT_SECRET_KEY → helper refuses.

    Without this gate, the chat path would silently mint JWTs against the
    fallback ``test-jwt-secret-key-minimum-32-chars!!`` constant — a
    production deployment would think it's authenticated and the secret
    would be public.
    """
    from app.chat.config import ChatConfig
    from app.main import _chat_jwt_secret_ok

    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    cfg = ChatConfig(enabled=True)
    assert _chat_jwt_secret_ok(cfg) is False


def test_chat_refuses_short_jwt_secret(monkeypatch):
    """JWT_SECRET_KEY < 32 chars → refused as too weak."""
    from app.chat.config import ChatConfig
    from app.main import _chat_jwt_secret_ok

    monkeypatch.setenv("JWT_SECRET_KEY", "too-short")
    monkeypatch.delenv("TESTING", raising=False)
    cfg = ChatConfig(enabled=True)
    assert _chat_jwt_secret_ok(cfg) is False


# ---------------------------------------------------------------------------
# ANTHROPIC_API_KEY presence gate
# ---------------------------------------------------------------------------


def test_chat_refused_without_anthropic_key(monkeypatch):
    """chat.enabled=true with no ANTHROPIC_API_KEY → helper refuses."""
    from app.chat.config import ChatConfig
    from app.main import _chat_anthropic_key_ok

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    cfg = ChatConfig(enabled=True)
    assert _chat_anthropic_key_ok(cfg) is False


def _set_wif_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_FEDERATION_RULE_ID", "fdrl_x")
    monkeypatch.setenv("ANTHROPIC_ORGANIZATION_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("ANTHROPIC_SERVICE_ACCOUNT_ID", "svac_x")
    monkeypatch.setenv("ANTHROPIC_IDENTITY_TOKEN", "e.y.z")


def test_chat_workload_identity_accepts_without_static_key(monkeypatch):
    """workload_identity mode: NO static key, but the federation env is set → accepted.

    Regression for Devin #885: the gate previously demanded ANTHROPIC_API_KEY
    unconditionally, silently disabling chat in keyless mode. Runs with TESTING
    unset so the real gate logic is exercised.
    """
    from app.chat.config import ChatConfig
    from app.main import _chat_anthropic_key_ok

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    _set_wif_env(monkeypatch)
    assert _chat_anthropic_key_ok(ChatConfig(enabled=True, llm_auth="workload_identity")) is True


def test_chat_workload_identity_refused_when_federation_env_incomplete(monkeypatch):
    """workload_identity mode with the federation env missing → refuse loudly."""
    from app.chat.config import ChatConfig
    from app.main import _chat_anthropic_key_ok

    for var in (
        "ANTHROPIC_API_KEY",
        "TESTING",
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_ORGANIZATION_ID",
        "ANTHROPIC_SERVICE_ACCOUNT_ID",
        "ANTHROPIC_IDENTITY_TOKEN",
        "ANTHROPIC_IDENTITY_TOKEN_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    assert _chat_anthropic_key_ok(ChatConfig(enabled=True, llm_auth="workload_identity")) is False


def _vertex_cfg(**overrides):
    from app.chat.config import ChatConfig

    kwargs = {
        "enabled": True,
        "llm_provider": "vertex",
        "vertex_project_id": "proj-1",
        "vertex_region": "europe-west1",
    }
    kwargs.update(overrides)
    return ChatConfig(**kwargs)


def test_chat_llm_provider_unknown_refused(monkeypatch):
    """An unknown chat.llm.provider refuses at boot — never silently falls
    back to anthropic (a fallback would switch which credential spends money)."""
    from app.main import _chat_llm_provider_ok

    monkeypatch.setenv("TESTING", "1")  # even the test bypass must not save it
    assert _chat_llm_provider_ok(_vertex_cfg(llm_provider="bedrock")) is False


def test_chat_vertex_refuses_malformed_project_and_region(monkeypatch):
    """A project/region outside the Google resource-id character set is refused
    at boot.

    Both values are interpolated into the outbound Vertex URL — the region into
    the HOSTNAME — so a value carrying '/', '.', '@' or ':' would either send
    the server-side Google OAuth token somewhere that is not Google, or walk
    the signed request off its path. It also could never equal the project /
    location a native Vertex path parses to, so without this gate every sandbox
    request 403s with no boot-time signal.
    """
    from app.main import _chat_llm_provider_ok

    monkeypatch.setenv("TESTING", "1")  # config-shape checks run before the bypass
    monkeypatch.delenv("LLM_DISPATCHER_URL", raising=False)

    for region in ("evil.com/x", "europe-west1.evil.com", "eu@west", "eu/../x", "-eu"):
        assert _chat_llm_provider_ok(_vertex_cfg(vertex_region=region)) is False, region
    for project in ("proj/../x", "proj?a=b", "proj#x", "-proj", "a" * 65):
        assert _chat_llm_provider_ok(_vertex_cfg(vertex_project_id=project)) is False, project

    # The shapes operators actually write still pass.
    for region in ("global", "us-east5", "europe-west1"):
        assert _chat_llm_provider_ok(_vertex_cfg(vertex_region=region)) is True, region


def test_chat_gateway_boots_only_on_an_allowlisted_address(monkeypatch, tmp_path):
    import yaml

    from app import instance_config
    from app.chat.config import ChatConfig
    from app.main import _chat_anthropic_key_ok, _chat_llm_provider_ok

    cfg = ChatConfig(enabled=True, llm_provider="gateway")
    for var in ("LLM_DISPATCHER_URL", "ANTHROPIC_API_KEY", "TESTING"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"chat": {"llm": {"provider": "gateway", "gateway": {"base_url": "https://gw.internal:4000"}}}})
    )
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "gw.internal:4000")
    assert _chat_llm_provider_ok(cfg) is True
    assert _chat_anthropic_key_ok(cfg) is True
    monkeypatch.setenv("LLM_DISPATCHER_URL", "http://dispatcher:8600")
    assert _chat_llm_provider_ok(cfg) is True
    assert (
        _chat_llm_provider_ok(ChatConfig(enabled=True, llm_provider="gateway", llm_auth="workload_identity")) is False
    )
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "other.internal")
    assert _chat_llm_provider_ok(cfg) is False


def _main_cfg(**overrides):
    from app.chat.config import ChatConfig

    kwargs = {"enabled": True, "llm_provider": "anthropic", "follows_main": True, "main_kind": "anthropic"}
    kwargs.update(overrides)
    return ChatConfig(**kwargs)


@pytest.mark.parametrize(
    ("overrides", "dispatcher", "switch", "ok"),
    [
        ({}, "", True, True),
        ({}, "", False, False),
        ({"llm_provider": "vertex", "main_kind": "vertex"}, "", True, False),
        (
            {
                "llm_provider": "vertex",
                "main_kind": "vertex",
                "vertex_project_id": "main-proj",
                "vertex_region": "global",
            },
            "",
            True,
            True,
        ),
        ({"llm_provider": "main", "main_kind": "openai"}, "", True, False),
        ({"llm_provider": "main", "main_kind": "openai_compat"}, "", True, False),
        ({"llm_auth": "workload_identity"}, "", True, False),
        ({}, "http://dispatcher:8600", True, False),
    ],
)
def test_chat_main_provider_boots_only_on_a_claude_main_provider(monkeypatch, overrides, dispatcher, switch, ok):
    from app.main import _chat_llm_provider_ok

    monkeypatch.setattr("app.chat.llm_main.switch_on", lambda: switch)
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("LLM_DISPATCHER_URL", dispatcher)
    assert _chat_llm_provider_ok(_main_cfg(**overrides)) is ok


def test_chat_main_provider_needs_the_main_key_not_the_chat_key(monkeypatch):
    from app.chat import llm_main
    from app.main import _chat_anthropic_key_ok

    monkeypatch.delenv("TESTING", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-chat-KEY")
    monkeypatch.setattr(llm_main, "main_anthropic_key", lambda: "")
    assert _chat_anthropic_key_ok(_main_cfg()) is False
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setattr(llm_main, "main_anthropic_key", lambda: "sk-ant-main-KEY")
    assert _chat_anthropic_key_ok(_main_cfg()) is True


_NAMED = {
    "providers": {
        "router": {"provider": "openai_compat", "base_url": "https://llm.example.com/v1", "models": ["open-large"]}
    }
}
_ALL_NAMED = {"conversation": {"model": "open-large"}, "work": {"model": "open-large"}}


@pytest.mark.parametrize(
    ("harness", "copilot", "off", "ok"),
    [
        pytest.param("copilot", _ALL_NAMED, (), True, id="every-default-model-named"),
        pytest.param(
            "copilot",
            {"routing": {tier: {"model": "open-large"} for tier in ("light", "standard", "heavy")}},
            (),
            True,
            id="automatic-on-named-tiers",
        ),
        pytest.param("copilot", {"conversation": {"model": "open-large"}}, (), False, id="agent-runs-on-claude"),
        pytest.param("claude-code", _ALL_NAMED, (), False, id="claude-code-engine"),
        pytest.param("copilot", _ALL_NAMED, ("ai_settings_redesign",), False, id="redesign-switch-off"),
        pytest.param("copilot", _ALL_NAMED, ("copilot_model_providers",), False, id="providers-switch-off"),
    ],
)
def test_chat_without_a_claude_key_boots_only_when_it_needs_no_claude(monkeypatch, harness, copilot, off, ok):
    from app.chat.config import ChatConfig
    from app.main import _chat_anthropic_key_ok

    sections = {("chat", "copilot"): copilot, ("ai",): _NAMED}
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: sections.get(keys, default))
    monkeypatch.setattr("app.switches.switch_value", lambda name: name not in off)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    assert _chat_anthropic_key_ok(ChatConfig(enabled=True, provider="docker", harness=harness)) is ok


# ---------------------------------------------------------------------------
# Removed-provider refusal (the e2b provider was removed in 0.89.0)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Docker-provider gates (self-hosted sandbox)
# ---------------------------------------------------------------------------


def _docker_cfg(**over):
    from app.chat.config import ChatConfig

    kwargs = {"enabled": True, "provider": "docker"}
    kwargs.update(over)
    return ChatConfig(**kwargs)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"])
def test_docker_refuses_a_loopback_rails_url(monkeypatch, url):
    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("SERVER_URL", url)
    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    assert _chat_docker_rails_url_ok(_docker_cfg()) is False


def _pin_host_scope(monkeypatch, scope: str):
    """Pin what DNS says about the rails host.

    The gate asks the resolver for POSITIVE evidence before refusing, so every
    gate test must say which answer it is exercising — otherwise the verdict
    depends on whether the machine running the suite happens to resolve (or
    NXDOMAIN-hijack) an example.com name.
    """
    import app.chat.config as chat_config_mod

    monkeypatch.setattr(chat_config_mod, "resolved_host_scope", lambda host, **kw: scope)


def test_docker_refuses_a_public_rails_url_under_egress_mode_none(monkeypatch, caplog):
    """#2418: the shape every domain instance lands in.

    `SERVER_URL=https://<domain>` + the secure default
    `chat.docker_egress_mode: none` used to boot a healthy-looking instance
    whose every chat turn died with ECONNRESET — the sandbox's only network is
    an internal bridge with no route off the host and no external DNS, so it
    can neither resolve nor reach its own public hostname. Refuse, with the
    fix in the log line.
    """
    import logging

    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    _pin_host_scope(monkeypatch, "public")
    with caplog.at_level(logging.ERROR, logger="app.main"):
        assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is False
    msg = "\n".join(r.getMessage() for r in caplog.records)
    # The remedy must be the one that works: name the variable, the value, and
    # that the public origin can stay exactly as it is.
    assert "AGNES_INTERNAL_URL" in msg and "http://app:8000" in msg
    assert "SERVER_URL" in msg


def test_docker_internal_url_rescues_a_domain_instance(monkeypatch):
    """The fix the refusal advertises must actually pass the gate — with the
    public SERVER_URL left in place, which is the whole point (it still feeds
    OAuth redirects, magic links and the MCP issuer)."""
    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://app:8000")
    monkeypatch.delenv("TESTING", raising=False)
    assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is True
    # ...and on a bare host, where the sidecar adds the host-gateway mapping.
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://host.docker.internal:8000")
    assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is True


def test_docker_accepts_a_dotted_docker_network_alias(monkeypatch, caplog):
    """Devin Review on #2418: `sandbox_can_reach_directly` is lexical and reads
    every dotted non-IP name as public, but Docker's embedded DNS resolves
    network ALIASES and an alias may contain dots. An operator who attaches
    Agnes to the sandbox network as `agnes.internal` has a working topology;
    turning the old warning into a refusal would have taken their chat down.
    The refusal needs positive evidence, and a private resolution is not it.
    """
    import logging

    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://agnes.internal:8000")
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    # The lexical rule alone would reject this host — that is the premise.
    from app.chat.config import sandbox_can_reach_directly

    assert sandbox_can_reach_directly("agnes.internal") is False
    _pin_host_scope(monkeypatch, "private")
    with caplog.at_level(logging.WARNING, logger="app.main"):
        assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is True
    # ...and silently: a working topology must not be nagged about either.
    assert not [r for r in caplog.records if "container-reachable address" in r.getMessage()]


def test_docker_warns_but_boots_when_the_rails_host_cannot_be_resolved(monkeypatch, caplog):
    """A lookup that fails, times out, or is NXDOMAIN-hijacked is "cannot
    tell", and cannot-tell must never take an instance down — a transient
    resolver hiccup at boot would otherwise disable chat until someone noticed.
    """
    import logging

    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://agnes.internal:8000")
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    _pin_host_scope(monkeypatch, "unknown")
    with caplog.at_level(logging.WARNING, logger="app.main"):
        assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is True
    msg = "\n".join(r.getMessage() for r in caplog.records)
    assert "could not resolve" in msg and "AGNES_INTERNAL_URL" in msg


def test_the_resolver_probe_classifies_and_never_raises(monkeypatch):
    """`resolved_host_scope` unit contract, with the resolver stubbed so the
    verdict does not depend on the machine running the suite."""
    import socket

    from app.chat.config import resolved_host_scope

    def _infos(*addrs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addrs]

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _infos("172.18.0.4"))
    assert resolved_host_scope("agnes.internal") == "private"
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _infos("93.184.216.34"))
    assert resolved_host_scope("agnes.example.com") == "public"
    # Mixed answers tie-break toward private: this feeds a refusal, so the
    # tie belongs on the side that keeps a working instance running.
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: _infos("93.184.216.34", "10.1.2.3"))
    assert resolved_host_scope("split.example.com") == "private"

    def _boom(*a, **k):
        raise socket.gaierror("nope")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    assert resolved_host_scope("nx.example.com") == "unknown"
    # A hijacked/garbage answer is unknown too, not a silent "public".
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("not-an-ip", 0))])
    assert resolved_host_scope("hijacked.example.com") == "unknown"
    assert resolved_host_scope("") == "unknown"


def test_the_resolver_probe_survives_thread_exhaustion(monkeypatch):
    """The "never raises" contract has to hold for the thread machinery too.

    `Thread.start()` raises RuntimeError when the process cannot make another
    thread — outside the lookup body's own try — and the boot gate calls this
    inline, so a propagated exception would abort startup over a DNS
    convenience (Devin Review on #2548).
    """
    import threading

    from app.chat.config import resolved_host_scope
    from app.main import _chat_docker_rails_url_ok

    def _no_threads(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", _no_threads)
    assert resolved_host_scope("agnes.example.com") == "unknown"

    # ...and the gate above it still answers rather than blowing up the boot.
    monkeypatch.setenv("AGNES_INTERNAL_URL", "http://agnes.internal:8000")
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is True


def test_the_resolver_probe_does_not_hang_the_boot_or_the_shutdown(monkeypatch):
    """A black-holing resolver must cost the deadline — and nothing after it.

    Two halves, and the second is the one that is easy to get wrong (Devin
    Review on #2548): nothing can interrupt a running `getaddrinfo`, so
    "we stopped waiting" only holds if the thread still running it is
    ABANDONED at interpreter exit. A `ThreadPoolExecutor` is not — its
    workers are joined by `concurrent.futures.thread._python_exit` even
    after `shutdown(wait=False)` — so a query that is accepted and never
    answered would hold the process open past its stop grace period on the
    next rolling deploy. Hence: a daemon thread, asserted as such.
    """
    import socket
    import threading

    from app.chat.config import resolved_host_scope

    started_threads: list = []
    real_start = threading.Thread.start

    def _spy(self):
        started_threads.append(self)
        return real_start(self)

    monkeypatch.setattr(threading.Thread, "start", _spy)

    black_hole = threading.Event()

    def _slow(*a, **k):
        black_hole.wait()
        return []

    monkeypatch.setattr(socket, "getaddrinfo", _slow)
    try:
        assert resolved_host_scope("slow.example.com", timeout=0.2) == "unknown"
        workers = [t for t in started_threads if t.name == "agnes-rails-dns"]
        assert workers, "the lookup must run on its own named thread"
        assert all(t.daemon for t in workers), "the resolver thread must be a daemon"
        assert all(t.is_alive() for t in workers), "the probe answered only after the lookup returned"
    finally:
        black_hole.set()


@pytest.mark.parametrize("mode", ["open", "allowlist"])
def test_docker_does_not_refuse_a_public_rails_url_off_the_internal_bridge(monkeypatch, mode):
    """Only `none` is a refusal.

    `open` puts the sandbox on a routable bridge where a public origin simply
    works; `allowlist` rides the internal bridge but has a dual-homed proxy
    that can reach a public host, so that deployment is recoverable by
    allowlisting it — `egress_compose_mismatches` warns instead. Refusing
    either would break a deployment that works today.
    """
    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")
    monkeypatch.delenv("AGNES_INTERNAL_URL", raising=False)
    monkeypatch.delenv("TESTING", raising=False)
    assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode=mode)) is True


def test_docker_gate_judges_the_url_that_actually_ships(monkeypatch):
    """The gate resolves through the same function the sandbox env does, so a
    public AGNES_INTERNAL_URL is refused even when SERVER_URL is reachable —
    a gate reading its own chain would pass this and the sandbox would still
    be handed the unreachable host."""
    from app.main import _chat_docker_rails_url_ok

    monkeypatch.setenv("SERVER_URL", "http://app:8000")
    monkeypatch.setenv("AGNES_INTERNAL_URL", "https://agnes.example.com")
    monkeypatch.delenv("TESTING", raising=False)
    _pin_host_scope(monkeypatch, "public")
    assert _chat_docker_rails_url_ok(_docker_cfg(docker_egress_mode="none")) is False


# ---------------------------------------------------------------------------
# chat.docker_egress_mode=allowlist ↔ the egress-proxy sidecar (#1250)
#
# Allowlist mode splits enforcement across two owners: the app puts every
# sandbox on an `internal: true` network with no route out, and the
# compose-owned egress-proxy sidecar is the ONLY way off it. That is
# fail-CLOSED for security, but it used to be silent: the sidecar sits behind
# the `chat-docker-egress` compose profile, so a stack brought up without that
# profile ran every sandbox with zero egress and nothing said so — and with the
# profile inactive `docker compose up -d` does not even manage (recreate,
# restart, health-check) a proxy container that already exited.
#
# The gate below is the app's half of the coupling: a deployment configured for
# allowlist mode refuses to spawn the ChatManager when the proxy is unreachable,
# naming the profile to enable. The provisioning half (the host scripts
# activating that profile from the configured mode) is
# tests/test_startup_chat_egress_profile.py.
# ---------------------------------------------------------------------------


def _free_port() -> int:
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_allowlist_refuses_when_the_egress_proxy_is_unreachable(monkeypatch, caplog):
    """Configured for allowlist, no proxy answering → chat is refused loudly
    with the compose profile named, not booted with sandboxes that silently
    have no egress at all."""
    import asyncio
    import logging

    import app.main as main_mod

    monkeypatch.delenv("TESTING", raising=False)
    # One attempt: this test is about the refusal, not the boot-race retries.
    monkeypatch.setattr(main_mod, "_EGRESS_PROXY_PROBE_ATTEMPTS", 1)
    cfg = _docker_cfg(
        docker_egress_mode="allowlist",
        docker_egress_proxy_url=f"http://127.0.0.1:{_free_port()}",
    )
    with caplog.at_level(logging.ERROR, logger="app.main"):
        assert asyncio.run(main_mod._chat_docker_egress_proxy_ok(cfg)) is False
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "--profile chat-docker-egress" in joined, "the refusal must name the profile to enable"
    assert "refusing to spawn ChatManager" in joined


@pytest.mark.parametrize("shape", ["http://127.0.0.1:{port}", "127.0.0.1:{port}"])
def test_allowlist_accepts_a_reachable_egress_proxy(monkeypatch, shape):
    """The supported shape — proxy listening — still comes up.

    Both spellings of the URL count: the value is handed to sandboxes verbatim
    as HTTP_PROXY, where a schemeless `host:port` is conventionally accepted,
    so the gate must not refuse a deployment that actually works.
    """
    import asyncio
    import socket

    import app.main as main_mod

    monkeypatch.delenv("TESTING", raising=False)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    try:
        cfg = _docker_cfg(
            docker_egress_mode="allowlist",
            docker_egress_proxy_url=shape.format(port=srv.getsockname()[1]),
        )
        assert asyncio.run(main_mod._chat_docker_egress_proxy_ok(cfg)) is True
    finally:
        srv.close()


def test_a_malformed_proxy_url_refuses_chat_instead_of_aborting_startup(monkeypatch, caplog):
    """`urlparse(...).port` raises ValueError on ATTRIBUTE ACCESS for a
    non-numeric or out-of-range port. Unguarded that escaped this gate — whose
    docstring promises it never raises — and took the whole instance down (API,
    admin UI, and the scheduler that depends on it) over a chat-only sidecar's
    URL. The gate must refuse chat and leave everything else running
    (Devin Review on #2417)."""
    import asyncio
    import logging

    import app.main as main_mod

    monkeypatch.delenv("TESTING", raising=False)
    for bad in ("proxy:notaport", "proxy:99999", "http://proxy:-1"):
        cfg = _docker_cfg(docker_egress_mode="allowlist", docker_egress_proxy_url=bad)
        with caplog.at_level(logging.ERROR, logger="app.main"):
            # is False, not "raises" — the point is that it returns.
            assert asyncio.run(main_mod._chat_docker_egress_proxy_ok(cfg)) is False, bad
        joined = " ".join(r.getMessage() for r in caplog.records)
        assert "refusing to spawn ChatManager" in joined, bad
        assert "--profile chat-docker-egress" in joined, bad
        caplog.clear()
