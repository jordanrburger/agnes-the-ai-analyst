"""A hosted data app's container reaches what it needs and nothing else.

AGN-001 (TEAG-138): the container joined `agnes-apps`, shared with
`apps-runner` — the one process holding the Docker socket — and with every
other app's container. An app runs code its author wrote, so that adjacency
was reachable by design.

These assert the topology, which is where the property actually lives: the
container's bridge is `internal`, so what it cannot route to, it cannot reach
however its code is written.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from src.data_apps.spec import EGRESS_PROXY_URL, NETWORK, egress_env

COMPOSE = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())


def _networks_of(service: str) -> set[str]:
    return set(COMPOSE["services"][service].get("networks") or {})


class TestTheBridgeIsInternal:
    def test_the_data_app_bridge_has_no_route_out(self):
        """The enforcement behind the egress allowlist. Without this the env
        vars below are advisory: a container that ignores them dials out
        directly."""
        assert COMPOSE["networks"][NETWORK]["internal"] is True

    def test_the_runner_is_not_on_it(self):
        """`apps-runner` is the only process holding the Docker socket."""
        assert NETWORK not in _networks_of("apps-runner")

    def test_the_app_is_on_it(self):
        """Ingress addresses the container by name, and the app's own data
        calls go to AGNES_INTERNAL_URL over this bridge."""
        assert NETWORK in _networks_of("app")

    def test_its_egress_proxy_is_on_it(self):
        assert NETWORK in _networks_of("dataapps-egress-proxy")

    def test_chat_sandboxes_are_not_on_it(self):
        """Their bridge is `agnes-apps-internal`. Sharing one would have made
        every hosted app a neighbour of every chat sandbox."""
        assert NETWORK not in _networks_of("egress-proxy")


class TestTheEgressPolicyIsItsOwn:
    def test_data_apps_do_not_share_the_chat_allowlist(self):
        """Two policies, two proxies. One allowlist would either widen what a
        chat sandbox may reach or break apps whose dependency host is not on
        it."""
        chat = COMPOSE["services"]["egress-proxy"]["environment"]
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert any(e.startswith("EGRESS_ALLOW_HOSTS=${EGRESS_ALLOW_HOSTS") for e in chat), chat
        assert any(e.startswith("EGRESS_ALLOW_HOSTS=${DATA_APPS_EGRESS_ALLOW_HOSTS") for e in apps), apps

    def test_the_default_allowlist_is_any_host(self):
        """The runtime image installs the app's dependencies at container
        start, so a narrow default breaks hosted apps rather than hardening
        them. `*` still cannot reopen metadata or private addresses."""
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert "EGRESS_ALLOW_HOSTS=${DATA_APPS_EGRESS_ALLOW_HOSTS:-*}" in apps

    def test_private_addresses_stay_blocked_by_default(self):
        """What keeps the runner and other services out of reach even with an
        open host allowlist."""
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert "EGRESS_BLOCK_PRIVATE=${DATA_APPS_EGRESS_BLOCK_PRIVATE:-1}" in apps


class TestTheContainerEnv:
    def test_outbound_traffic_is_pointed_at_the_proxy(self):
        env = egress_env({"egress_proxy_url": EGRESS_PROXY_URL})
        assert env["HTTP_PROXY"] == EGRESS_PROXY_URL
        assert env["HTTPS_PROXY"] == EGRESS_PROXY_URL
        assert env["http_proxy"] == EGRESS_PROXY_URL

    def test_the_agnes_server_bypasses_the_proxy(self):
        """It is on the same bridge, so that call is a direct hop. Routing it
        through a proxy that denies private addresses would break the app's
        own data access."""
        env = egress_env({"egress_proxy_url": EGRESS_PROXY_URL})
        assert "app" in env["NO_PROXY"].split(",")
        assert "127.0.0.1" in env["NO_PROXY"].split(",")

    def test_no_proxy_url_means_no_env(self):
        """An operator who has not configured one gets today's behaviour, not
        a container pointed at a proxy that is not there."""
        assert egress_env({}) == {}

    @pytest.mark.parametrize("key", ["HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"])
    def test_the_lowercase_twin_is_set_too(self, key):
        """Tools split on which spelling they honour; set both."""
        env = egress_env({"egress_proxy_url": EGRESS_PROXY_URL})
        assert env[key.lower()] == env[key]


class TestReadinessSurvivesTheIsolation:
    """Taking the runner off the apps' network took away the thing it used to
    check readiness with: a TCP connect to `agnes-dataapp-<slug>:8888` by
    name. Left alone, every deploy would have stalled in `deploying` until
    the stale reaper failed it. The probe moved inside the container.
    """

    def test_the_spec_carries_a_healthcheck(self):
        from src.data_apps.spec import build_container_spec

        spec = build_container_spec(
            {"id": "a", "slug": "s", "repo_mode": "internal", "env": "{}", "owner_user_id": "o"},
            defaults={
                "runtime_image": "img",
                "default_cpus": "1",
                "default_mem_limit": "1g",
                "container_pids_limit": 512,
            },
            data_dir="/d",
        )
        assert spec["healthcheck"]["test"][0] == "CMD"
        assert spec["internal_network"] is True

    def test_a_healthy_container_is_ready(self):
        from services.apps_runner.api import _ready

        assert _ready(_FakeContainer({"State": {"Health": {"Status": "healthy"}}})) is True

    def test_a_starting_container_is_not_ready(self):
        from services.apps_runner.api import _ready

        assert _ready(_FakeContainer({"State": {"Health": {"Status": "starting"}}})) is False

    def test_a_container_with_no_healthcheck_is_probed_not_assumed(self):
        """A container started from a spec written before this change has no
        health block, so it is probed by exec rather than assumed either way.
        `_FakeContainer` cannot exec, which is the unknown case."""
        from services.apps_runner.api import _ready

        assert _ready(_FakeContainer({"State": {}})) is False


class _FakeContainer:
    def __init__(self, attrs):
        self.attrs = attrs


class TestTheProxyEnvReachesEveryClient:
    def test_node_is_told_to_honour_the_proxy(self):
        """Node's built-in `fetch` ignores HTTP_PROXY unless asked, so a Node
        app would try a direct connection and find no route."""
        env = egress_env({"egress_proxy_url": EGRESS_PROXY_URL})
        assert env["NODE_USE_ENV_PROXY"] == "1"


class TestTheConfigKeyIsHonestAboutItself:
    """instance.yaml is the readable copy; the proxy reads its own
    environment. Compose passes that variable to `app` as well, so this is a
    real comparison rather than a warning that the two MIGHT differ."""

    @staticmethod
    def _warning(monkeypatch, configured, enforced):
        import app.api.data_apps as mod

        monkeypatch.setattr(mod, "feature_enabled", lambda *a, **k: True)
        monkeypatch.setattr(mod, "_effective_config", lambda: {"egress_allow_hosts": configured})
        if enforced is None:
            monkeypatch.delenv("DATA_APPS_EGRESS_ALLOW_HOSTS", raising=False)
        else:
            monkeypatch.setenv("DATA_APPS_EGRESS_ALLOW_HOSTS", enforced)
        return mod.egress_allowlist_warning()

    def test_a_real_disagreement_is_reported_with_both_sides(self, monkeypatch):
        """The likely drift: an operator narrows the YAML and the proxy still
        allows everything, so apps reach more than the operator believes."""
        msg = self._warning(monkeypatch, ["pypi.org"], "*")
        assert msg
        assert "pypi.org" in msg and "'*'" in msg

    def test_agreement_is_silent(self, monkeypatch):
        assert self._warning(monkeypatch, ["*"], "*") is None

    def test_order_and_spacing_do_not_count_as_a_disagreement(self, monkeypatch):
        assert self._warning(monkeypatch, ["b.example", "a.example"], "a.example, b.example") is None

    def test_no_enforcing_copy_is_silent(self, monkeypatch):
        """An older compose file, or a deployment not running the proxy:
        nothing to compare against, so nothing worth saying."""
        assert self._warning(monkeypatch, ["pypi.org"], None) is None


class TestTheRunnerIsOffEveryAppBridge:
    """Taking it off the NEW bridge alone would have left the old adjacency
    intact for apps that predate this change: an upgrade recreates compose
    services, not the per-app containers, so those stay on `agnes-apps` until
    their next deploy. The runner reaches containers through the Docker socket
    and opens no socket to one, so it needs neither bridge.
    """

    def test_the_runner_is_not_on_the_legacy_apps_bridge(self):
        assert "agnes-apps" not in _networks_of("apps-runner")

    def test_the_runner_keeps_the_sandbox_bridge(self):
        """The sandbox gateway does reach each sandbox's envd by IP."""
        assert "agnes-kai-sandbox" in _networks_of("apps-runner")


class TestLegacyContainersAreProbed:
    """A container with no health block is probed by running the check inside
    it over the socket. Calling it ready just because it is running would flip
    `deploying` to `running` while the app is still booting, and the waking
    page reloads the moment that happens."""

    def test_a_legacy_container_that_answers_is_ready(self):
        from services.apps_runner.api import _ready

        assert _ready(_ExecContainer({"State": {}}, exit_code=0)) is True

    def test_a_legacy_container_that_does_not_answer_yet_is_not_ready(self):
        from services.apps_runner.api import _ready

        assert _ready(_ExecContainer({"State": {}}, exit_code=1)) is False

    def test_a_probe_that_cannot_run_is_not_ready(self):
        """An unknown is not a success. A false "ready" sends people to an app
        that does not answer; a false "not ready" leaves the row in
        `deploying` until `reap-idle` marks it `error` — visible, and fixed by
        a redeploy."""
        from services.apps_runner.api import _ready

        assert _ready(_ExecContainer({"State": {}}, raises=True)) is False


class _ExecContainer:
    def __init__(self, attrs, exit_code=0, raises=False):
        self.attrs = attrs
        self._exit_code = exit_code
        self._raises = raises

    def exec_run(self, cmd):
        if self._raises:
            raise RuntimeError("exec unavailable")

        class _Result:
            exit_code = self._exit_code

        return _Result()
