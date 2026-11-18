"""Which bridges a hosted data app's container is on, and who else is there.

These assert the COMPOSE topology — the services and networks declared in
`docker-compose.yml` — not the live reachability of two running app
containers. App-to-app traffic is deliberately still possible (they share the
bridge); what these pin is that `apps-runner` and the chat-sandbox services
are not on it, and that the bridge is `internal`.

AGN-001 (TEAG-138): the container joined `agnes-apps`, shared with
`apps-runner` — the one process holding the Docker socket — and with every
other app's container. An app runs code its author wrote, so that adjacency
was reachable by design.

These assert the topology, which is where the property actually lives: the
container's bridge is `internal`, so what it cannot route to, it cannot reach
however its code is written.
"""

from __future__ import annotations

import ast
import contextlib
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

    def test_the_chat_sandbox_services_are_not_on_it(self):
        """Their bridge is `agnes-apps-internal`. Sharing one would have made
        every hosted app a neighbour of every chat sandbox.

        Checked through the services compose declares — the sandbox containers
        themselves are created at runtime by the gateway, so a compose-level
        test can only pin the services that define their network.
        """
        assert NETWORK not in _networks_of("egress-proxy")
        assert "agnes-apps-internal" not in _networks_of("dataapps-egress-proxy")


class TestTheEgressPolicyIsItsOwn:
    def test_data_apps_do_not_share_the_chat_allowlist(self):
        """Two policies, two proxies. One allowlist would either widen what a
        chat sandbox may reach or break apps whose dependency host is not on
        it."""
        chat = COMPOSE["services"]["egress-proxy"]["environment"]
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert any(e.startswith("EGRESS_ALLOW_HOSTS=${EGRESS_ALLOW_HOSTS") for e in chat), chat
        assert "EGRESS_ALLOW_HOSTS=*" in apps, apps

    def test_the_allowlist_is_any_host_and_static(self):
        """The runtime image installs the app's dependencies at container
        start, so a narrow value breaks hosted apps. It is deliberately not
        configurable yet: a knob only reachable by editing .env by hand is not
        one a fleet instance has, and wiring a real one is a decision of its
        own rather than a rider on the isolation."""
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert "EGRESS_ALLOW_HOSTS=*" in apps
        assert not any("${" in e and "ALLOW_HOSTS" in e for e in apps), apps

    def test_private_addresses_stay_blocked(self):
        """What keeps the runner and other services out of reach even with an
        open host allowlist."""
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert "EGRESS_BLOCK_PRIVATE=1" in apps

    def test_only_web_ports_leave(self):
        apps = COMPOSE["services"]["dataapps-egress-proxy"]["environment"]
        assert "EGRESS_ALLOW_PORTS=80,443" in apps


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


class TestTheIsolationIsNotTakenOnTrust:
    """The runner decides whether a network must be `internal` from the name
    it knows, not from the flag the caller sent.

    During a rolling upgrade an older control plane sends a spec with neither
    the flag nor the new network name. Taking that spec at its word would put
    the app back on a routable bridge, which is the one outcome this change
    exists to prevent.
    """

    def test_the_runner_pins_the_isolated_network_by_name(self):
        from services.apps_runner.api import _INTERNAL_APP_NETWORK
        from src.data_apps.spec import NETWORK

        assert _INTERNAL_APP_NETWORK == NETWORK

    def test_the_spec_the_control_plane_sends_asks_for_it_too(self):
        """Belt and braces: a current spec says so as well, so a runner that
        predates the name pin still creates it internal."""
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
        assert spec["internal_network"] is True


def _wait_for_free_probe_slots(timeout_s: float = 10.0) -> None:
    """Block until every readiness-probe slot is back in the module semaphore.

    A slot is returned when the probe WORK ends, not when the caller stops
    waiting. The wedged-probe tests below `release.set()` in their `finally`,
    but the worker threads still have to wake and run their own `finally`
    before the slots come back — on a loaded CI runner the next test in the
    same xdist worker started first and found the semaphore empty ("no
    readiness probe slot free"). Waiting for the drain, rather than swapping
    in a fresh semaphore, is deliberate: a late worker would release into the
    replacement and leave it over-counted.
    """
    import time

    import services.apps_runner.api as runner

    deadline = time.monotonic() + timeout_s
    while runner._probe_slots._value < runner._PROBE_POOL_WORKERS:
        if time.monotonic() > deadline:
            raise AssertionError(
                f"readiness probe slots still held after {timeout_s}s "
                f"({runner._probe_slots._value}/{runner._PROBE_POOL_WORKERS} free)"
            )
        time.sleep(0.01)


class TestTheReadinessProbeIsBounded:
    @pytest.fixture(autouse=True)
    def _probe_slots_start_and_end_free(self):
        _wait_for_free_probe_slots()
        yield
        _wait_for_free_probe_slots()

    def test_a_wedged_probe_releases_the_caller(self):
        """The deadline has to actually bound the WAIT, not just be declared.

        The first version wrapped the worker in `with ThreadPoolExecutor(...)`,
        whose exit calls `shutdown(wait=True)` — so it waited for exactly the
        call it was supposed to stop waiting for. It read correctly and did
        nothing, which is why this measures elapsed time rather than trusting
        the code to mean what it says.
        """
        import threading
        import time

        from services.apps_runner.api import _exec_with_deadline

        release = threading.Event()

        class _Wedged:
            def exec_run(self, cmd):
                release.wait(30)
                return type("R", (), {"exit_code": 0})()

        started = time.monotonic()
        try:
            with pytest.raises(TimeoutError):
                _exec_with_deadline(_Wedged(), ["true"], 1)
            elapsed = time.monotonic() - started
            assert elapsed < 5, f"caller was held {elapsed:.1f}s by a wedged probe"
        finally:
            release.set()

    def test_the_probe_pool_is_bounded(self):
        """A daemon that wedges must not be able to leak a thread per poll."""
        from services.apps_runner.api import _PROBE_POOL_WORKERS

        assert 0 < _PROBE_POOL_WORKERS <= 8

    def test_a_full_pool_answers_now_instead_of_queueing(self):
        """Bounding the threads alone left the QUEUE unbounded: `submit`
        accepts regardless, so every poll during a Docker outage appended
        another pending exec, and on recovery that backlog ran first while
        fresh probes waited behind it. A poll that finds no slot free has to
        be answered now, and "not ready" is the honest answer when the daemon
        cannot be asked at all.
        """
        import threading
        import time

        import services.apps_runner.api as runner
        from services.apps_runner.api import _PROBE_POOL_WORKERS, _exec_with_deadline
        from tests._wait import wait_until

        release = threading.Event()

        class _Wedged:
            def exec_run(self, cmd):
                release.wait(30)
                return type("R", (), {"exit_code": 0})()

        def _hold():
            with contextlib.suppress(Exception):
                _exec_with_deadline(_Wedged(), ["true"], 1)

        try:
            for _ in range(_PROBE_POOL_WORKERS):
                threading.Thread(target=_hold, daemon=True).start()
            wait_until(lambda: runner._probe_slots._value == 0)

            started = time.monotonic()
            with pytest.raises(TimeoutError, match="slot free"):
                _exec_with_deadline(_Wedged(), ["true"], 5)
            elapsed = time.monotonic() - started
            assert elapsed < 1, f"a full pool queued for {elapsed:.1f}s instead of answering"
        finally:
            release.set()

    def test_a_failed_submit_returns_its_slot(self):
        """`_work` carries the release, so a submit that never runs it would
        keep the slot forever — a few of those and nothing without a health
        block is ever reported ready again."""
        import services.apps_runner.api as runner

        before = runner._probe_slots._value

        class _Broken:
            def submit(self, *a, **k):
                raise RuntimeError("cannot schedule new futures")

        original = runner._probe_pool
        runner._probe_pool = _Broken()
        try:
            for _ in range(runner._PROBE_POOL_WORKERS + 2):
                with pytest.raises(RuntimeError):
                    runner._exec_with_deadline(object(), ["true"], 1)
        finally:
            runner._probe_pool = original

        assert runner._probe_slots._value == before

    def test_the_probe_deadline_is_under_the_callers_timeout(self):
        """`exec_run` has no transport timeout of its own, so a wedged daemon
        would hold a worker for the Docker client's full timeout while the
        caller gave up long before — once per waking app, per poll."""
        from services.apps_runner.api import _DOCKER_TIMEOUT_DEFAULT, _READY_PROBE_DEADLINE_S
        from src.data_apps.runner_client import _DEFAULT_TIMEOUT

        assert _READY_PROBE_DEADLINE_S < _DEFAULT_TIMEOUT < _DOCKER_TIMEOUT_DEFAULT


class TestNoShadowedDefinitions:
    """Twice in this change a span-based edit left the old definition behind,
    and the later one silently shadowed the newer — once in this file (two
    identical test classes) and once in the runner (an `_exec_with_deadline`
    without the slot bound, which is what the pool test above actually
    caught). Python allows it and nothing warns, so pin it.
    """

    @pytest.mark.parametrize(
        "module_path",
        ["services/apps_runner/api.py", "src/data_apps/spec.py", __file__],
    )
    def test_no_top_level_name_is_bound_twice(self, module_path):
        """Assignments count, not only `def` and `class`.

        The first version of this test checked definitions alone and missed a
        duplicate `_READY_PROBE_DEADLINE_S` sitting a few lines away from it —
        the exact failure it was written for. A constant bound twice is worse
        than a function: editing the earlier one looks like it worked and
        changes nothing.
        """
        tree = ast.parse(Path(module_path).read_text())
        seen: dict[str, int] = {}
        duplicates = []

        def _note(name: str, lineno: int) -> None:
            if name in seen:
                duplicates.append(f"{name} (lines {seen[name]} and {lineno})")
            seen[name] = lineno

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _note(node.name, node.lineno)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        _note(target.id, node.lineno)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                _note(node.target.id, node.lineno)

        assert not duplicates, f"{module_path} binds the same name twice: {duplicates}"
