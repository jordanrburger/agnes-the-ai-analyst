"""apps-runner `/e2b/*` — the E2B-wire-compatible gateway the kai-agent engine's
`keboola` sandbox backend talks to (services/apps_runner/kai_sandbox_gateway.py).

Same seam as the other sidecar tests (`api._docker` swapped for a fake daemon),
plus a REAL envd stand-in: an HTTPS server presenting the very certificate the
gateway minted for the container, so the data-plane tests prove the TLS pin,
the token swap and byte-exact streaming rather than a mocked transport.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import ssl
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import docker.errors
import httpx
import pytest
from fastapi.testclient import TestClient

from services.apps_runner import kai_sandbox_gateway as gw
from tests._wait import wait_until

KEY = "e2b_" + "a" * 40
IMAGE = "registry.example/kai-sandbox:1.0.0"
NETWORK = "agnes-kai-sandbox"
AUTH = {"X-API-KEY": KEY}


# --- fake Docker daemon ------------------------------------------------------


class FakeContainer:
    def __init__(self, daemon, name: str, kwargs: dict):
        self.daemon = daemon
        self.id = secrets.token_hex(32)
        self.name = name
        self.status = "running"
        self.kwargs = kwargs
        self.removed = False
        self.renames: list[str] = []
        env = kwargs.get("environment") or {}
        self.attrs = {
            "Id": self.id,
            "Image": daemon.images.by_ref.get(kwargs.get("_image") or "", ""),
            "Created": "2026-09-10T10:00:00Z",
            "Config": {"Env": [f"{k}={v}" for k, v in env.items()], "Labels": kwargs.get("labels") or {}},
            "NetworkSettings": {"Networks": {kwargs.get("network") or "": {"IPAddress": "127.0.0.1"}}},
        }
        self.labels = kwargs.get("labels") or {}

    def reload(self):
        pass

    def rename(self, name):
        """docker-py renames by container id, and the daemon keeps the same
        container — which is why the gateway's pool lock, not Docker, is what
        stops two creates claiming one spare."""
        if name in self.daemon.containers.by_name:
            raise docker.errors.APIError("name already in use", response=_Resp(409))
        self.daemon.containers.by_name.pop(self.name, None)
        self.name = name
        self.daemon.containers.by_name[name] = self
        self.renames.append(name)

    def pause(self):
        if self.status != "running":
            raise docker.errors.APIError("not running", response=_Resp(409))
        self.status = "paused"

    def unpause(self):
        if self.status != "paused":
            raise docker.errors.APIError("not paused", response=_Resp(409))
        self.status = "running"

    def stop(self, timeout=None):
        if self.status == "paused":
            raise docker.errors.APIError("cannot stop a paused container", response=_Resp(409))
        self.status = "exited"
        self.attrs["NetworkSettings"]["Networks"][self.kwargs.get("network") or ""]["IPAddress"] = ""

    def start(self):
        if self.status == "running":
            return
        self.status = "running"
        self.attrs["NetworkSettings"]["Networks"][self.kwargs.get("network") or ""]["IPAddress"] = "127.0.0.1"

    def remove(self, force=False):
        self.removed = True
        self.daemon.containers.by_name.pop(self.name, None)


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code
        self.url = "http+docker://localhost/fake"
        self.reason = "fake"


class _Net:
    def __init__(self, name):
        self.name = name


class FakeContainers:
    def __init__(self, daemon):
        self.daemon = daemon
        self.by_name: dict[str, FakeContainer] = {}
        self.run_calls: list[dict] = []

    def run(self, image, **kwargs):
        self.run_calls.append({"image": image, **kwargs})
        c = FakeContainer(self.daemon, kwargs["name"], {**kwargs, "_image": image})
        # A container that was just run is new. FakeContainer's class default
        # stays in the past so a test can hand-build an old orphan; only this
        # path stamps the clock, which is what the age rules read.
        c.attrs["Created"] = time.strftime("%Y-%m-%dT%H:%M:%S.000000000Z", time.gmtime())
        self.by_name[c.name] = c
        hook = self.daemon.on_run
        if hook is not None:
            hook(c)
        return c

    def get(self, name):
        try:
            return self.by_name[name]
        except KeyError:
            raise docker.errors.NotFound(name) from None

    def list(self, all=False, filters=None):
        # docker-py: `label` is one "k=v" or a list of them, ANDed.
        labels = (filters or {}).get("label") or []
        wanted = [labels] if isinstance(labels, str) else list(labels)
        out = []
        for c in self.by_name.values():
            matches = True  # (`all` here is docker-py's kwarg, not the builtin)
            for want in wanted:
                k, _, v = want.partition("=")
                matches = matches and c.labels.get(k) == v
            if matches:
                out.append(c)
        return out


class FakeNetworks:
    def __init__(self, names):
        self.names = set(names)

    def list(self, names=None):
        return [_Net(n) for n in self.names if not names or any(n.find(q) >= 0 for q in names)]


class _Image:
    def __init__(self, image_id):
        self.id = image_id


class FakeImages:
    """`images.get(ref)` the way the daemon answers it: a reference resolves to
    an image ID, and the same mutable tag can resolve somewhere else after a
    pull."""

    def __init__(self):
        self.by_ref: dict[str, str] = {IMAGE: "sha256:" + "1" * 64}

    def get(self, ref):
        try:
            return _Image(self.by_ref[ref])
        except KeyError:
            raise docker.errors.ImageNotFound(ref) from None


class FakeDocker:
    def __init__(self, networks=(NETWORK,)):
        self.containers = FakeContainers(self)
        self.networks = FakeNetworks(networks)
        self.images = FakeImages()
        self.on_run = None


# --- fake envd: a real TLS server wearing the container's certificate --------


class EnvdHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    hits: ClassVar[list[str]] = []

    def log_message(self, *_a):  # quiet
        pass

    def _headers_json(self) -> bytes:
        return json.dumps({k.lower(): v for k, v in self.headers.items()}).encode()

    def do_GET(self):
        EnvdHandler.hits.append(f"GET {self.path}")
        if self.path == "/health":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path.startswith("/echo"):
            body = self._headers_json()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Envd-Marker", "one")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "application/connect+json")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for chunk in (b"first|", b"second|", b"third"):
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                self.wfile.flush()
                time.sleep(0.05)
            self.wfile.write(b"0\r\n\r\n")
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        EnvdHandler.hits.append(f"POST {self.path}")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        out = json.dumps(
            {"len": len(body), "body": body.decode("latin-1"), "token": self.headers.get("X-Access-Token")}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class FakeEnvd:
    """Bound first (so the port is known before the gateway reads its config),
    TLS-wrapped with the container's credentials once ``containers.run`` hands
    them over, then served in a thread."""

    def __init__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), EnvdHandler)
        self.port = self.server.server_address[1]
        self.thread = None
        self.tmp = tempfile.TemporaryDirectory()

    def serve_with(self, cert_pem: str, key_pem: str):
        cert = os.path.join(self.tmp.name, "cert.pem")
        key = os.path.join(self.tmp.name, "key.pem")
        with open(cert, "w") as f:
            f.write(cert_pem)
        with open(key, "w") as f:
            f.write(key_pem)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        self.server.socket = ctx.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        if self.thread is not None:  # shutdown() blocks until serve_forever() notices; never started = nothing to stop
            self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()


def _serve_on_run(envd: FakeEnvd):
    """Dress the stand-in in the first container's certificate.

    One server can only present one certificate, and every container gets its
    own — so in a test that starts several, only the first one's envd answers.
    That is enough for most of them; a test that needs a working data plane on
    more than one container asks for the `shared_credentials` fixture, which
    makes every container present the certificate this stand-in is wearing.
    """

    def hook(container: FakeContainer):
        if envd.thread is not None:
            return
        env = container.kwargs["environment"]
        envd.serve_with(env["KAI_POD_TLS_CERT"], env["KAI_POD_TLS_KEY"])

    return hook


@pytest.fixture
def shared_credentials(monkeypatch):
    """Mint one credential set for every container in this test, so the single
    TLS stand-in is a valid envd for all of them. Only the isolation between
    containers is given up — everything the gateway does with the credentials
    is unchanged."""
    creds = gw.mint_credentials()
    monkeypatch.setattr(gw, "mint_credentials", lambda: creds)
    return creds


@pytest.fixture
def gateway(monkeypatch, tmp_path):
    envd = FakeEnvd()
    monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", KEY)
    monkeypatch.setenv("KAI_SANDBOX_IMAGE", IMAGE)
    monkeypatch.setenv("KAI_SANDBOX_NETWORK", NETWORK)
    monkeypatch.setenv("KAI_SANDBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "app-state"))
    monkeypatch.setenv("KAI_SANDBOX_READY_TIMEOUT_S", "3")
    monkeypatch.setenv("KAI_SANDBOX_PROXY_READY_TIMEOUT_S", "3")
    monkeypatch.setenv("KAI_SANDBOX_ENVD_PORT", str(envd.port))
    from services.apps_runner import api

    fake = FakeDocker()
    fake.on_run = _serve_on_run(envd)
    monkeypatch.setattr(api, "_docker", lambda: fake)
    gw.reset_state()
    EnvdHandler.hits = []
    client = TestClient(api.app)
    try:
        yield client, fake, envd, tmp_path / "state"
    finally:
        gw.reset_state()
        envd.close()


def _create(client, **body):
    payload = {
        "templateID": "kai",
        "timeout": 3600,
        "metadata": {"chatId": "c1", "projectId": "p1", "userId": "u1"},
        "secure": True,
        "allow_internet_access": True,
        "network": {"allowPublicTraffic": False},
        "autoPause": True,
        "autoResume": {"enabled": True},
    }
    payload.update(body)
    return client.post("/e2b/sandboxes", json=payload, headers=AUTH)


def _data_headers(sandbox: dict, **extra) -> dict:
    return {"E2b-Sandbox-Id": sandbox["sandboxID"], "X-Access-Token": sandbox["envdAccessToken"], **extra}


# --- control plane -------------------------------------------------------------


def test_control_plane_requires_the_gateway_key(gateway, monkeypatch):
    client, *_ = gateway
    assert client.post("/e2b/sandboxes", json={"templateID": "kai"}).status_code == 401
    r = client.post("/e2b/sandboxes", json={"templateID": "kai"}, headers={"X-API-KEY": "e2b_" + "b" * 40})
    assert r.status_code == 401 and r.json() == {"code": 401, "message": "invalid API key"}
    # A key that is not e2b-shaped is never accepted, even when it matches:
    # the SDK would refuse it client-side, so a deployment carrying one is
    # misconfigured and the gateway fails closed rather than half-works.
    monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", "not-a-key")
    assert client.get("/e2b/sandboxes/kai000000000000", headers={"X-API-KEY": "not-a-key"}).status_code == 401


def test_create_runs_the_image_with_credentials_limits_and_answers_the_sdk_shape(gateway):
    client, fake, _envd, state_dir = gateway
    r = _create(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert gw.SANDBOX_ID_RE.match(body["sandboxID"])
    assert body["templateID"] == "kai" and body["clientID"] == "kai-sandbox" and body["envdVersion"] == "0.7.0"
    assert body["state"] == "running" and body["metadata"] == {"chatId": "c1", "projectId": "p1", "userId": "u1"}
    assert body["trafficAccessToken"] is None and body["domain"] is None
    assert body["startedAt"].endswith("Z") and body["endAt"] > body["startedAt"]

    (call,) = fake.containers.run_calls
    assert call["image"] == IMAGE
    assert call["name"] == "agnes-kaisbx-" + body["sandboxID"]
    env = call["environment"]
    assert set(env) == {
        "KAI_ENVD_ACCESS_TOKEN",
        "KAI_SNAPSHOTD_ACCESS_TOKEN",
        "KAI_POD_TLS_CERT",
        "KAI_POD_TLS_KEY",
        "KAI_SANDBOX_ID",
    }
    assert env["KAI_ENVD_ACCESS_TOKEN"] != env["KAI_SNAPSHOTD_ACCESS_TOKEN"]
    assert "BEGIN CERTIFICATE" in env["KAI_POD_TLS_CERT"] and "BEGIN PRIVATE KEY" in env["KAI_POD_TLS_KEY"]
    assert call["labels"] == {
        "agnes.kai-sandbox": "1",
        "agnes.kai-sandbox.id": body["sandboxID"],
        "agnes.kai-sandbox.scope": gw._cfg().scope,  # this gateway's, so parallel stacks never sweep each other
    }
    assert call["network"] == NETWORK
    assert call["mem_limit"] == "1g" and call["nano_cpus"] == 1_000_000_000 and call["pids_limit"] == 512
    assert call["security_opt"] == ["no-new-privileges:true"] and call["tmpfs"] == {"/tmp": ""} and call["init"] is True

    # The SDK token is derived, never the container's envd token.
    container = fake.containers.by_name[call["name"]]
    assert body["envdAccessToken"] == gw.access_token(KEY, body["sandboxID"], container.id)
    assert body["envdAccessToken"] != env["KAI_ENVD_ACCESS_TOKEN"]
    # Readiness was probed against the real TLS envd, and the record persisted.
    assert "GET /health" in EnvdHandler.hits
    saved = json.loads((state_dir / f"{body['sandboxID']}.json").read_text())
    assert saved["container_id"] == container.id and saved["state"] == "running"
    assert "KAI_" not in json.dumps(saved)  # no credential at rest in the state file


def test_create_refuses_network_options_the_bridge_cannot_express(gateway):
    client, fake, *_ = gateway
    for body, message in (
        ({"network": {"allowPublicTraffic": True}}, "only network.allowPublicTraffic:false is supported"),
        ({"network": {"allowOut": ["1.2.3.4/32"]}}, "only network.allowPublicTraffic:false is supported"),
        ({"network": {"unknownField": 1}}, "malformed request body"),
        ({"allowOut": ["1.2.3.4/32"]}, "per-sandbox egress rules are not supported"),
        ({"allow_internet_access": False}, "allow_internet_access:false is not supported"),
        ({"allowInternetAccess": False}, "allow_internet_access:false is not supported"),
    ):
        r = _create(client, **body)
        assert r.status_code == 400, (body, r.text)
        assert r.json() == {"code": 400, "message": message}
    assert fake.containers.run_calls == []  # refused BEFORE anything was created
    assert client.post("/e2b/sandboxes", content=b"{not json", headers=AUTH).status_code == 400


def test_create_without_image_or_network_fails_closed(gateway, monkeypatch):
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_IMAGE", "")
    r = _create(client)
    assert r.status_code == 503 and "KAI_SANDBOX_IMAGE" in r.json()["message"]
    monkeypatch.setenv("KAI_SANDBOX_IMAGE", IMAGE)
    fake.networks.names.clear()
    r = _create(client)
    assert r.status_code == 503 and NETWORK in r.json()["message"]
    assert fake.containers.run_calls == []


def test_get_connect_timeout_and_delete_lifecycle(gateway):
    client, fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]

    r = client.get(f"/e2b/sandboxes/{sid}", headers=AUTH)
    assert r.status_code == 200 and r.json()["state"] == "running"
    assert r.json()["envdAccessToken"] == sb["envdAccessToken"]

    before = time.time()
    assert client.post(f"/e2b/sandboxes/{sid}/timeout", json={"timeout": 60}, headers=AUTH).status_code == 204
    saved = json.loads((state_dir / f"{sid}.json").read_text())
    assert before + 55 <= saved["expires_at"] <= time.time() + 61  # absolute overwrite from now
    assert client.post(f"/e2b/sandboxes/{sid}/timeout", json={}, headers=AUTH).status_code == 400
    assert client.post(f"/e2b/sandboxes/{sid}/timeout", json={"timeout": "x"}, headers=AUTH).status_code == 400

    # connect on a running sandbox: 200, deadline only ever moves outwards
    r = client.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 30}, headers=AUTH)
    assert r.status_code == 200 and r.json()["sandboxID"] == sid
    assert json.loads((state_dir / f"{sid}.json").read_text())["expires_at"] == saved["expires_at"]
    r = client.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 3600}, headers=AUTH)
    assert r.status_code == 200
    assert json.loads((state_dir / f"{sid}.json").read_text())["expires_at"] > saved["expires_at"]
    # an absent body is legal on connect
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 200

    assert client.delete(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 204
    assert fake.containers.by_name == {}
    assert not (state_dir / f"{sid}.json").exists()
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404
    assert client.delete(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404  # SDK reads: already gone
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404  # SandboxNotFoundError
    assert client.get("/e2b/sandboxes/not-an-id", headers=AUTH).status_code == 404


def test_deadline_pauses_the_container_and_connect_resumes_it(gateway):
    client, fake, _envd, state_dir = gateway
    sb = _create(client, timeout=1).json()
    sid = sb["sandboxID"]
    container = fake.containers.by_name["agnes-kaisbx-" + sid]

    # Nothing happens before the deadline; at the deadline docker pause.
    _run(gw.reap_once(time.time() + 5))
    assert container.status == "paused"
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).json()["state"] == "paused"
    assert json.loads((state_dir / f"{sid}.json").read_text())["state"] == "paused"
    # A frozen envd must not be dialled: the data plane says "not reachable"
    # (502 is what isRunning() reads as false) instead of hanging.
    r = client.get("/e2b/health", headers=_data_headers(sb))
    assert r.status_code == 502

    # connect resumes: 201 (the SDK's "it was paused" signal), running again.
    r = client.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 3600}, headers=AUTH)
    assert r.status_code == 201, r.text
    assert container.status == "running" and r.json()["state"] == "running"
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 204
    # Idempotent: a second reap pass with the far-future deadline does nothing.
    _run(gw.reap_once())
    assert container.status == "running"


def test_paused_sandbox_is_removed_after_max_age(gateway, monkeypatch):
    client, fake, _envd, state_dir = gateway
    monkeypatch.setenv("KAI_SANDBOX_PAUSED_MAX_AGE_S", "100")
    sb = _create(client, timeout=1).json()
    sid = sb["sandboxID"]
    now = time.time() + 5
    _run(gw.reap_once(now))
    assert fake.containers.by_name["agnes-kaisbx-" + sid].status == "paused"
    _run(gw.reap_once(now + 50))
    assert "agnes-kaisbx-" + sid in fake.containers.by_name  # not yet
    _run(gw.reap_once(now + 200))
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name
    assert not (state_dir / f"{sid}.json").exists()
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404


def test_not_implemented_surfaces_answer_501_behind_auth(gateway):
    client, *_ = gateway
    sid = "kai" + "0" * 12
    for method, path in (
        ("POST", f"/e2b/sandboxes/{sid}/pause"),
        ("POST", f"/e2b/sandboxes/{sid}/snapshots"),
        ("GET", f"/e2b/sandboxes/{sid}/metrics"),
        ("GET", "/e2b/sandboxes"),
        ("GET", "/e2b/v2/sandboxes"),
        ("POST", "/e2b/templates"),
        ("GET", "/e2b/v3/templates"),
        ("POST", "/e2b/snapshots/abc"),
        ("GET", "/e2b/volumes"),
        ("POST", "/e2b/events/webhooks"),
    ):
        r = client.request(method, path, headers=AUTH)
        assert r.status_code == 501, (method, path, r.status_code)
        assert r.json()["code"] == 501
        # ...and never proxied without the key: the data plane carries no API key.
        assert client.request(method, path).status_code == 401, (method, path)
    assert client.get("/e2b/healthz").status_code == 200


# --- data plane ----------------------------------------------------------------


def test_proxy_forwards_to_envd_with_the_container_token_and_streams(gateway):
    client, fake, _envd, _ = gateway
    sb = _create(client).json()
    container = fake.containers.by_name["agnes-kaisbx-" + sb["sandboxID"]]
    envd_token = container.kwargs["environment"]["KAI_ENVD_ACCESS_TOKEN"]

    r = client.get(
        "/e2b/echo?x=1",
        headers=_data_headers(
            sb, **{"Accept-Encoding": "gzip", "E2b-Sandbox-Port": "49983", "Keepalive-Ping-Interval": "50"}
        ),
    )
    assert r.status_code == 200, r.text
    seen = r.json()
    assert seen["x-access-token"] == envd_token  # swapped: the SDK's derived token never reaches envd
    assert seen["e2b-sandbox-id"] == sb["sandboxID"] and seen["keepalive-ping-interval"] == "50"
    assert seen["accept-encoding"] == "identity"  # the SDK's gzip offer never reaches envd
    assert r.headers["x-envd-marker"] == "one"
    assert EnvdHandler.hits[-1] == "GET /echo?x=1"

    payload = b"\x00\x01binary body \xff" * 100
    r = client.post(
        "/e2b/process.Process/Start",
        content=payload,
        headers=_data_headers(sb, **{"Content-Type": "application/connect+proto"}),
    )
    assert r.status_code == 200
    assert r.json()["len"] == len(payload) and r.json()["token"] == envd_token

    with client.stream("GET", "/e2b/stream", headers=_data_headers(sb)) as r:
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/connect+json"
        chunks = list(r.iter_raw())
    # Byte-exact passthrough of a chunked Connect stream. (The TestClient's
    # in-memory transport reassembles the body, so chunk boundaries cannot be
    # asserted here; the gateway hands `aiter_raw()` to a StreamingResponse,
    # which uvicorn flushes per chunk.)
    assert b"".join(chunks) == b"first|second|third"


def test_proxy_authenticates_in_the_data_plane_dialect(gateway):
    client, _fake, _envd, _ = gateway
    sb = _create(client).json()
    ok = _data_headers(sb)
    assert client.get("/e2b/health").status_code == 400  # no sandbox header
    assert (
        client.get("/e2b/health", headers={"E2b-Sandbox-Id": "../etc", "X-Access-Token": "a" * 64}).status_code == 502
    )
    assert client.get("/e2b/health", headers={**ok, "X-Access-Token": "short"}).status_code == 401
    assert client.get("/e2b/health", headers={**ok, "X-Access-Token": "b" * 64}).status_code == 401
    unknown = {"E2b-Sandbox-Id": "kai" + "f" * 12, "X-Access-Token": "b" * 64}
    assert client.get("/e2b/health", headers=unknown).status_code == 502  # gone = 502, never 404
    assert client.get("/e2b/health", headers=ok).status_code == 204


def test_proxy_refuses_a_server_with_another_certificate(gateway, monkeypatch):
    client, _fake, _envd, _ = gateway
    sb = _create(client).json()
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 204
    # Same address, a different certificate (an IP reused by someone else).
    other = FakeEnvd()
    creds = gw.mint_credentials()
    other.serve_with(creds.cert_pem, creds.key_pem)
    try:
        monkeypatch.setenv("KAI_SANDBOX_ENVD_PORT", str(other.port))
        monkeypatch.setenv("KAI_SANDBOX_PROXY_READY_TIMEOUT_S", "0.5")
        rec = gw._registry[sb["sandboxID"]]
        rec.client = None  # drop the pooled connection to the genuine server
        r = client.get("/e2b/echo", headers=_data_headers(sb))
        assert r.status_code == 502
        assert not any(h == "GET /echo" for h in EnvdHandler.hits[-3:])  # nothing was sent past the handshake
    finally:
        other.close()


# --- restart durability ----------------------------------------------------------


def test_registry_recovers_from_state_file_and_container_after_restart(gateway):
    client, _fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    gw.reset_state()  # the sidecar was replaced (auto-upgrade tick)
    r = client.get(f"/e2b/sandboxes/{sb['sandboxID']}", headers=AUTH)
    assert r.status_code == 200 and r.json()["envdAccessToken"] == sb["envdAccessToken"]
    # Credentials came back from the container's env: the pinned TLS client works.
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 204


def test_recovery_treats_an_exited_container_as_gone(gateway):
    client, fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "exited"
    gw.reset_state()
    # 404 on connect is the one signal the engine's keboola backend accepts as
    # "build a fresh sandbox"; the dead container and its record are cleaned up.
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name
    assert not (state_dir / f"{sid}.json").exists()


def test_recovery_never_addresses_a_replaced_container(gateway):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    name = "agnes-kaisbx-" + sid
    imposter = FakeContainer(fake, name, {"environment": {}, "network": NETWORK})
    fake.containers.by_name[name] = imposter
    gw.reset_state()
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404
    assert imposter.removed is False  # not ours to remove
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 502


def test_reconcile_removes_labelled_containers_nothing_can_address(gateway):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    orphan = FakeContainer(
        fake,
        "agnes-kaisbx-kai" + "9" * 12,
        {
            "environment": {},
            "network": NETWORK,
            "labels": {"agnes.kai-sandbox": "1", "agnes.kai-sandbox.scope": gw._cfg().scope},
        },
    )
    fake.containers.by_name[orphan.name] = orphan
    gw.reset_state()
    _run(gw.reconcile())
    assert orphan.removed is True
    assert "agnes-kaisbx-" + sb["sandboxID"] in fake.containers.by_name
    assert sb["sandboxID"] in gw._registry


# --- what the proxy must not carry, and what a state file may not claim ----------


def test_the_gateway_key_is_never_proxied_into_a_sandbox(gateway):
    """`X-API-KEY` creates and kills every sandbox on this gateway, and the far
    end of the proxy is a container running the agent's own code. The SDK puts
    it on control-plane calls only — which is why dropping it here has to be a
    rule rather than an assumption about callers."""
    client, *_ = gateway
    sb = _create(client).json()
    r = client.get("/e2b/echo", headers=_data_headers(sb, **AUTH))
    assert r.status_code == 200
    seen = r.json()  # the stand-in echoes the headers it was handed
    assert "x-api-key" not in seen
    assert seen["x-access-token"] != sb["envdAccessToken"]  # swapped, as always


def test_a_record_may_only_address_this_gateways_container_for_this_sandbox(gateway):
    """The container id check answers "is this the one the file named", which
    is a different question from "is this ours". A state file naming a
    container by a name and id its writer knows would pass the first and fail
    this one — and the container is let go of, never touched."""
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    container.labels = {"agnes.kai-sandbox": "1", "agnes.kai-sandbox.scope": "someone-else"}
    gw.reset_state()

    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404
    assert container.removed is False  # not ours to remove
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 502


def test_an_unusable_state_file_stops_blocking_the_sweep(gateway):
    """`_sweepable` reads "a state file exists" as "a record addresses this
    container". A file we refuse to load would therefore keep its container off
    the sweep for good — an orphan nothing can address and nothing removes."""
    client, fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    (state_dir / f"{sid}.json").write_text("{ this is not json")
    fake.containers.by_name["agnes-kaisbx-" + sid].attrs["Created"] = "2026-01-01T00:00:00Z"
    gw.reset_state()

    assert _run(gw.reconcile()) is True
    assert fake.containers.by_name.get("agnes-kaisbx-" + sid) is None  # swept, not orphaned
    assert not (state_dir / f"{sid}.json").exists()
    assert (state_dir / f"{sid}.json.invalid").read_text() == "{ this is not json"  # kept for a look


def test_well_formed_json_that_is_not_a_record_is_quarantined_too(gateway, shared_credentials):
    """Parsing is not the same as being a record. A list, a string, a missing
    `container_id`, a non-numeric deadline — all valid JSON that then raises
    while the record is built. Unhandled, that propagates out of `reconcile`,
    which the background loop retries forever on the same file: no record ever
    recovered, no deadline ever enforced, every orphan left unswept."""
    client, fake, _envd, state_dir = gateway
    bodies = ["[]", '"a string"', "123", '{"id": "%s"}', '{"id": "%s", "container_id": 1, "expires_at": "soon"}']
    for body in bodies:
        sb = _create(client).json()
        sid = sb["sandboxID"]
        (state_dir / f"{sid}.json").write_text(body.replace("%s", sid))
        fake.containers.by_name["agnes-kaisbx-" + sid].attrs["Created"] = "2026-01-01T00:00:00Z"
        gw.reset_state()

        assert _run(gw.reconcile()) is True  # never raises, never wedges the loop
        assert fake.containers.by_name.get("agnes-kaisbx-" + sid) is None  # swept, not orphaned
        assert (state_dir / f"{sid}.json.invalid").exists()


def test_a_state_file_that_cannot_be_renamed_aside_is_deleted(gateway, monkeypatch):
    """Getting the file out of the way is the part that matters; keeping a copy
    is a convenience. A file left in place would pin its container out of the
    sweep's reach for good."""
    client, fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    (state_dir / f"{sid}.json").write_text("{ not json")
    fake.containers.by_name["agnes-kaisbx-" + sid].attrs["Created"] = "2026-01-01T00:00:00Z"
    monkeypatch.setattr(Path, "replace", lambda self, target: (_ for _ in ()).throw(OSError("read-only")), raising=True)
    gw.reset_state()

    assert _run(gw.reconcile()) is True
    assert not (state_dir / f"{sid}.json").exists()
    assert fake.containers.by_name.get("agnes-kaisbx-" + sid) is None


def test_a_state_file_naming_a_different_sandbox_is_ignored(gateway):
    """`_forget` builds a filesystem path out of the record's id, so the id has
    to be the filename and not whatever the file says. The state directory
    lives in the `/data` volume several containers share, so this is enforced
    rather than assumed."""
    client, _fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    saved = json.loads((state_dir / f"{sid}.json").read_text())
    saved["id"] = "../../../../tmp/kai000000000000"
    (state_dir / f"{sid}.json").write_text(json.dumps(saved))
    gw.reset_state()

    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404
    assert sid not in gw._registry
    assert (state_dir / f"{sid}.json.invalid").exists()  # aside, so the sweep can see the container


# --- primitives ----------------------------------------------------------------


def test_access_token_is_stable_and_bound_to_key_sandbox_and_container():
    t = gw.access_token(KEY, "kai000000000001", "c" * 64)
    assert len(t) == 64 and t == gw.access_token(KEY, "kai000000000001", "c" * 64)
    assert t != gw.access_token(KEY, "kai000000000002", "c" * 64)
    assert t != gw.access_token(KEY, "kai000000000001", "d" * 64)
    assert t != gw.access_token("e2b_" + "b" * 40, "kai000000000001", "c" * 64)


def test_mint_credentials_shape():
    from cryptography import x509

    creds = gw.mint_credentials()
    cert = x509.load_pem_x509_certificate(creds.cert_pem.encode())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == ["kai-sandbox.internal"]
    assert cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    assert creds.key_pem.startswith("-----BEGIN PRIVATE KEY-----")
    assert len(creds.envd_token) == 64 and len(creds.helper_token) == 64 and creds.envd_token != creds.helper_token


def _run(coro):
    import asyncio

    return asyncio.run(coro)


def test_sidecar_lifespan_runs_the_gateway_loop_only_when_enabled(monkeypatch, tmp_path):
    """The reconcile + reaper loop is the sidecar's only background work and
    must not run on a deployment that never configured the gateway."""
    from services.apps_runner import api, render_api

    fake = FakeDocker()
    monkeypatch.setattr(api, "_docker", lambda: fake)
    monkeypatch.setattr(render_api, "_used", threading.Event())
    monkeypatch.setenv("KAI_SANDBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("KAI_SANDBOX_IMAGE", IMAGE)
    listed: list[dict] = []
    original = fake.containers.list

    def spy(*a, **kw):
        listed.append(kw)
        return original(*a, **kw)

    fake.containers.list = spy
    gw.reset_state()

    monkeypatch.delenv("KAI_SANDBOX_GATEWAY_KEY", raising=False)
    with TestClient(api.app) as client:
        assert client.get("/e2b/healthz").status_code == 200
    assert listed == []  # disabled: no reconcile, no Docker traffic

    monkeypatch.setenv("KAI_SANDBOX_GATEWAY_KEY", KEY)
    with TestClient(api.app) as client:
        assert client.get("/e2b/healthz").status_code == 200
        wait_until(lambda: listed)
    assert listed and "agnes.kai-sandbox=1" in listed[0]["filters"]["label"]  # reconcile ran once enabled


# --- review follow-ups (Devin on #2449) -----------------------------------------


def test_a_cached_record_notices_its_container_exited(gateway):
    """No restart in between: the record is still in memory when envd dies.
    Every control-plane call must still read through to the daemon, or connect
    answers 200 for a corpse and the engine never gets the 404 that lets it
    build a fresh sandbox."""
    client, fake, _envd, state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "exited"
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name  # the corpse is removed
    assert not (state_dir / f"{sid}.json").exists()
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).status_code == 404
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 502


def test_a_cached_record_adopts_a_pause_done_outside_the_gateway(gateway):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "paused"  # an operator's `docker pause`
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).json()["state"] == "paused"
    r = client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH)
    assert r.status_code == 201 and fake.containers.by_name["agnes-kaisbx-" + sid].status == "running"


def test_create_removes_the_container_when_its_record_cannot_be_written(gateway, monkeypatch):
    client, fake, _envd, _state_dir = gateway

    def broken_save(_cfg, _rec):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gw, "_save", broken_save)
    r = _create(client)
    assert r.status_code == 500 and r.json() == {"code": 500, "message": "failed to create sandbox"}
    assert fake.containers.run_calls, "the container was started..."
    assert fake.containers.by_name == {}, "...and removed again: nothing can address it"
    assert gw._registry == {}


def test_connect_racing_the_deadline_reaper_ends_running(gateway, monkeypatch):
    """The reaper is pausing the sandbox exactly as a new turn connects. The
    connect must wait for the pause to finish, then resume — never observe
    'running', extend the lease, and be paused underneath."""
    import asyncio

    from services.apps_runner import api

    _client, fake, _envd, _state_dir = gateway
    real_pause = gw._pause_container
    pausing = threading.Event()
    finish_pause = threading.Event()

    def slow_pause(rec):
        pausing.set()
        assert finish_pause.wait(5)
        return real_pause(rec)

    monkeypatch.setattr(gw, "_pause_container", slow_pause)

    async def _until(predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0)

    async def scenario():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as c:
            created = await c.post("/e2b/sandboxes", json={"templateID": "kai", "timeout": 1}, headers=AUTH)
            assert created.status_code == 201, created.text
            sid = created.json()["sandboxID"]
            reap = asyncio.create_task(gw.reap_once(time.time() + 5))
            assert await asyncio.to_thread(pausing.wait, 5)
            lock = gw._registry[sid].lock
            connect_task = asyncio.create_task(
                c.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 3600}, headers=AUTH)
            )
            await _until(lambda: lock._waiters)
            finish_pause.set()
            connect = await connect_task
            await reap
            return sid, connect

    sid, connect = asyncio.run(scenario())
    assert connect.status_code == 201, connect.text  # it saw the pause complete, then resumed
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    assert container.status == "running"
    assert gw._registry[sid].state == "running"
    assert gw._registry[sid].expires_at > time.time() + 3000


# --- review follow-ups, round 2 --------------------------------------------------


def test_reconcile_removes_nothing_when_the_state_directory_is_unreadable(gateway, monkeypatch):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()

    def unreadable(_cfg):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(gw, "_list_state_ids", unreadable)
    gw.reset_state()
    assert _run(gw.reconcile()) is False  # "cannot tell" is not "none"
    assert "agnes-kaisbx-" + sb["sandboxID"] in fake.containers.by_name  # untouched


def test_reconcile_leaves_another_gateways_containers_alone(gateway):
    client, fake, _envd, _state_dir = gateway
    _create(client)
    other = FakeContainer(
        fake,
        "agnes-kaisbx-kai" + "8" * 12,
        {
            "environment": {},
            "network": NETWORK,
            "labels": {"agnes.kai-sandbox": "1", "agnes.kai-sandbox.scope": "someone-else"},
        },
    )
    fake.containers.by_name[other.name] = other
    gw.reset_state()
    assert _run(gw.reconcile()) is True
    assert other.removed is False  # a parallel stack's sandbox is not ours to sweep
    (call,) = fake.containers.run_calls
    assert call["labels"]["agnes.kai-sandbox.scope"] == gw._cfg().scope


def test_background_loop_retries_reconcile_until_it_succeeds(gateway, monkeypatch):
    import asyncio

    outcomes = iter([False, False, True])
    calls: list[bool] = []

    async def flaky_reconcile():
        result = next(outcomes, True)
        calls.append(result)
        return result

    monkeypatch.setattr(gw, "reconcile", flaky_reconcile)
    passes: list[int] = []
    real_reap = gw.reap_once
    two_passes_after_success = asyncio.Event()

    async def counting_reap(*args, **kwargs):
        passes.append(len(calls))
        if passes.count(3) >= 2:
            two_passes_after_success.set()
        return await real_reap(*args, **kwargs)

    monkeypatch.setattr(gw, "reap_once", counting_reap)

    async def scenario():
        task = asyncio.create_task(gw.background_loop(interval_s=0.01))
        await asyncio.wait_for(two_passes_after_success.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(scenario())
    assert calls == [False, False, True]  # stopped retrying once it succeeded


def test_connect_reads_the_daemon_under_the_lock(gateway):
    """A record that thinks 'running' while the container is paused (an
    inspection that raced the reaper) must still unpause on connect."""
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    container.status = "paused"
    gw._registry[sid].state = "running"  # stale
    r = client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH)
    assert r.status_code == 201 and container.status == "running" and gw._registry[sid].state == "running"


def test_unlocked_lookups_never_move_a_record_towards_running(gateway):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    gw._registry[sid].state = "paused"  # the reaper's word
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "running"  # a stale-looking daemon answer
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).json()["state"] == "paused"
    # ...and connect, under the lock, settles it: unpause is a no-op, 200.
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 200
    assert gw._registry[sid].state == "running"


def test_numeric_settings_are_bounded(monkeypatch):
    monkeypatch.setenv("KAI_SANDBOX_CPUS", "-4")
    monkeypatch.setenv("KAI_SANDBOX_PIDS_LIMIT", "nan")
    monkeypatch.setenv("KAI_SANDBOX_DEFAULT_TIMEOUT_S", "inf")
    monkeypatch.setenv("KAI_SANDBOX_ENVD_PORT", "70000")
    monkeypatch.setenv("KAI_SANDBOX_READY_TIMEOUT_S", "0")
    cfg = gw._cfg()
    assert cfg.cpus == 1.0 and cfg.pids_limit == 512 and cfg.default_timeout_s == 300 and cfg.envd_port == 49983
    assert cfg.ready_timeout_s == 0  # zero is a legal "answer at once"


# --- review follow-ups, round 3 --------------------------------------------------


def test_reconcile_spares_a_container_whose_create_is_in_flight(gateway):
    """A create that raced reconcile: its container exists, its record is not
    written yet. Young containers are never swept; old, recordless ones are."""
    client, fake, _envd, _state_dir = gateway
    _create(client)
    labels = {"agnes.kai-sandbox": "1", "agnes.kai-sandbox.scope": gw._cfg().scope}
    young = FakeContainer(
        fake, "agnes-kaisbx-kai" + "a" * 12, {"environment": {}, "network": NETWORK, "labels": labels}
    )
    young.attrs["Created"] = time.strftime("%Y-%m-%dT%H:%M:%S.000000000Z", time.gmtime())
    old = FakeContainer(fake, "agnes-kaisbx-kai" + "b" * 12, {"environment": {}, "network": NETWORK, "labels": labels})
    fake.containers.by_name[young.name] = young
    fake.containers.by_name[old.name] = old
    gw.reset_state()
    assert _run(gw.reconcile()) is True
    assert young.removed is False and old.removed is True


def test_reconcile_spares_a_container_registered_since_the_listing(gateway):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client).json()
    # Simulate the race: the sweep sees the container while the record is only
    # in memory (state file written a moment later) — in-memory is enough.
    (_state_dir / f"{sb['sandboxID']}.json").unlink()
    fake.containers.by_name["agnes-kaisbx-" + sb["sandboxID"]].attrs["Created"] = "2026-01-01T00:00:00Z"
    assert _run(gw.reconcile()) is True
    assert "agnes-kaisbx-" + sb["sandboxID"] in fake.containers.by_name


def test_failed_pause_keeps_the_record_for_the_next_pass(gateway, monkeypatch):
    client, fake, _envd, _state_dir = gateway
    sb = _create(client, timeout=1).json()
    sid = sb["sandboxID"]
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    real_pause = container.pause
    attempts = {"n": 0}

    def flaky_pause():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise docker.errors.APIError("transient", response=_Resp(500))
        real_pause()

    container.pause = flaky_pause
    now = time.time() + 5
    _run(gw.reap_once(now))
    assert container.status == "running" and sid in gw._registry  # kept, still expired
    _run(gw.reap_once(now + 5))
    assert container.status == "paused" and gw._registry[sid].state == "paused"


def test_non_finite_timeouts_are_malformed_not_500(gateway):
    client, *_ = gateway
    sb = _create(client).json()
    sid = sb["sandboxID"]
    for body in (b'{"timeout": NaN}', b'{"timeout": Infinity}', b'{"timeout": -Infinity}'):
        r = client.post(
            f"/e2b/sandboxes/{sid}/timeout", content=body, headers={**AUTH, "Content-Type": "application/json"}
        )
        assert r.status_code == 400, (body, r.status_code)
        r = client.post(
            f"/e2b/sandboxes/{sid}/connect", content=body, headers={**AUTH, "Content-Type": "application/json"}
        )
        assert r.status_code == 400, (body, r.status_code)


def test_readyz_names_what_a_create_needs(gateway, monkeypatch):
    client, fake, *_ = gateway
    r = client.get("/e2b/readyz")
    assert r.status_code == 200 and r.json() == {
        "ready": True,
        "checks": {"api_key": True, "image": True, "network": True},
        "sandboxes": {
            "running": 0,
            "paused": 0,
            "stopped": 0,
            "spares": 0,
            "max_total": gw.DEFAULT_MAX_TOTAL_SANDBOXES,
        },
    }
    fake.networks.names.clear()
    monkeypatch.setenv("KAI_SANDBOX_IMAGE", "")
    r = client.get("/e2b/readyz")
    assert r.status_code == 503 and r.json()["checks"] == {"api_key": True, "image": False, "network": False}
    assert client.get("/e2b/healthz").status_code == 200  # liveness stays liveness


# --- review follow-ups, round 4 --------------------------------------------------


def test_recovery_stamps_paused_at_for_a_container_paused_before_the_save(gateway, monkeypatch):
    """Sidecar died between `docker pause` and `_save`: the file says running,
    the daemon says paused. Recovery must stamp paused_at or the paused-age
    reaper never retires the sandbox."""
    client, fake, _envd, _state_dir = gateway
    monkeypatch.setenv("KAI_SANDBOX_PAUSED_MAX_AGE_S", "100")
    sb = _create(client).json()
    sid = sb["sandboxID"]
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "paused"
    gw.reset_state()
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).json()["state"] == "paused"
    rec = gw._registry[sid]
    assert rec.paused_at is not None
    _run(gw.reap_once(time.time() + 200))
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name  # retired after the max age


def test_forget_closes_the_envd_client_on_its_own_loop_from_a_worker_thread():
    import asyncio

    closed = asyncio.Event()

    class FakeClient:
        async def aclose(self):
            closed.set()

    async def scenario():
        rec = gw.Sandbox(
            id="kai" + "c" * 12,
            container_id="x" * 64,
            container_name="agnes-kaisbx-kai" + "c" * 12,
            created_at=time.time(),
            expires_at=None,
            state="running",
            metadata={},
            template_id="kai",
        )
        rec.client, rec.client_loop = FakeClient(), asyncio.get_running_loop()
        gw._registry[rec.id] = rec
        # The path _inspect takes: a sync worker thread drops the record.
        await asyncio.to_thread(gw._forget, gw._cfg(), rec.id)
        await asyncio.wait_for(closed.wait(), 2)
        assert rec.client is None and rec.id not in gw._registry

    _run(scenario())


# --- warm pool -------------------------------------------------------------------


def _age_container(container, seconds: float):
    """Backdate a container so the pool's age rules see it as that old."""
    container.attrs["Created"] = time.strftime("%Y-%m-%dT%H:%M:%S.000000000Z", time.gmtime(time.time() - seconds))
    return container


def _fill_pool(gateway, n: int = 1, *, age_s: float = 60.0) -> list:
    """Run the pool's own maintenance until it has started `n` spares, then once
    more so the pass has seen them, then backdate them past the claimable age.

    A spare is built by the code under test, never hand-assembled, so a change
    to how one is minted shows up here. The extra pass is not bookkeeping: a
    pass starts its container AFTER writing what it saw, so a brand-new spare
    is claimable only from the next one — which in a running sidecar is 5 s
    later, the same moment it clears the boot-age gate.
    """
    _client, fake, _envd, _state = gateway
    for _ in range(n + 1):
        _run(gw.maintain_pool())
    spares = [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]
    assert len(spares) == n, [c.name for c in spares]
    return [_age_container(c, age_s) for c in spares]


def test_the_pool_is_off_unless_a_deployment_asks_for_one(gateway):
    """A spare is a container of a ~1.2 GB image holding memory whether or not
    anyone chats, so it is opt-in — the operator's own default."""
    client, fake, _envd, _state = gateway
    assert gw._cfg().warm_pool == 0
    _run(gw.maintain_pool())
    assert fake.containers.run_calls == []
    _create(client)
    assert len(fake.containers.run_calls) == 1  # a cold start, as before


def test_a_create_adopts_a_spare_by_renaming_it(gateway, monkeypatch):
    client, fake, _envd, _state_dir = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway)
    spare_id = spare.name.removeprefix("agnes-kaisbx-spare-")
    started = len(fake.containers.run_calls)

    body = _create(client).json()

    assert body["sandboxID"] == spare_id  # the spare was minted with its future identity
    assert len(fake.containers.run_calls) == started  # nothing new was started
    assert spare.renames == ["agnes-kaisbx-" + spare_id]
    assert fake.containers.by_name["agnes-kaisbx-" + spare_id] is spare
    # The one label a rename cannot fix stays correct, because it never had to
    # change: the id was minted with the spare.
    assert spare.labels["agnes.kai-sandbox.id"] == spare_id
    assert spare.kwargs["environment"]["KAI_SANDBOX_ID"] == spare_id
    # And the adopted sandbox is a sandbox like any other: derived token over
    # THIS container, a state file, a working data plane.
    assert body["envdAccessToken"] == gw.access_token(KEY, spare_id, spare.id)
    saved = json.loads((_state_dir / f"{spare_id}.json").read_text())
    assert saved["container_id"] == spare.id and saved["container_name"] == "agnes-kaisbx-" + spare_id
    assert client.get("/e2b/health", headers=_data_headers(body)).status_code in (200, 204)


def test_an_adopted_sandbox_is_reaped_and_recovered_like_any_other(gateway, monkeypatch):
    """The rename must leave nothing that only the pool understands: the
    deadline reaper, the state file and reconcile all key on the same name."""
    client, fake, _envd, _state_dir = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _fill_pool(gateway)
    sid = _create(client, timeout=1).json()["sandboxID"]

    _run(gw.reap_once(time.time() + 5))
    assert fake.containers.by_name["agnes-kaisbx-" + sid].status == "paused"
    gw.reset_state()
    assert _run(gw.reconcile()) is True
    assert gw._registry[sid].state == "paused"
    assert fake.containers.by_name["agnes-kaisbx-" + sid].removed is False


def test_two_creates_never_adopt_the_same_spare(gateway, shared_credentials, monkeypatch):
    """Docker would let them: docker-py renames by container id, so a second
    rename of the same container succeeds and quietly wins. The pool lock is
    what makes the claim one step."""
    _client, _fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "2")
    spares = _fill_pool(gateway, 2)
    spare_ids = {c.name.removeprefix("agnes-kaisbx-spare-") for c in spares}

    async def two_at_once():
        cfg = gw._cfg()
        return await asyncio.gather(gw._adopt_spare(cfg), gw._adopt_spare(cfg))

    first, second = _run(two_at_once())
    assert first is not None and second is not None
    assert {first.id, second.id} == spare_ids  # one each, not the same one twice
    assert first.container_id != second.container_id


def test_a_create_falls_back_to_a_cold_start_when_the_pool_is_empty(gateway, monkeypatch):
    client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    body = _create(client).json()
    assert len(fake.containers.run_calls) == 1
    assert fake.containers.run_calls[0]["name"] == "agnes-kaisbx-" + body["sandboxID"]


def test_a_spare_that_is_still_booting_is_left_alone(gateway, shared_credentials, monkeypatch):
    """Its envd is probably not up yet. Adopting it would be no faster than a
    cold start and a failed probe would destroy a container that was fine."""
    client, _fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway, age_s=1.0)
    body = _create(client).json()
    assert body["sandboxID"] != spare.name.removeprefix("agnes-kaisbx-spare-")
    assert spare.removed is False and spare.renames == []


def test_a_spare_whose_envd_is_dead_is_removed_not_handed_out(gateway, monkeypatch):
    client, _fake, envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway)
    envd.close()  # the real TLS stand-in stops answering; the probe now fails

    r = _create(client)
    assert r.status_code == 201
    assert spare.removed is True
    assert r.json()["sandboxID"] != spare.name.removeprefix("agnes-kaisbx-")


def test_a_spare_past_its_max_age_is_retired(gateway, monkeypatch):
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    monkeypatch.setenv("KAI_SANDBOX_SPARE_MAX_AGE_S", "120")
    (spare,) = _fill_pool(gateway, age_s=300.0)
    _run(gw.maintain_pool())
    assert spare.removed is True
    # The same pass refills: retiring one and starting one is still a single
    # container start, which is the budget a pass has.
    fresh = [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]
    assert len(fresh) == 1 and fresh[0] is not spare


def test_the_pool_fills_one_container_at_a_time_and_stops_at_the_target(gateway, monkeypatch):
    """Three spares over three passes, not three ~1.2 GB image starts at once
    competing with the chat the pool is there to speed up."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "3")
    counts = []
    for _ in range(5):
        _run(gw.maintain_pool())
        counts.append(len([c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]))
    assert counts == [1, 2, 3, 3, 3]


def test_reconcile_leaves_the_pool_alone_but_drains_it_once_it_is_off(gateway, monkeypatch):
    """A spare is unaddressable by design, so the "nothing can address it"
    sweep must not touch one — until there is no pool, which is also how a
    pool drains (the setting reaches this process on a container recreate, and
    reconcile runs once per start)."""
    _client, _fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway, age_s=600.0)

    assert _run(gw.reconcile()) is True
    assert spare.removed is False

    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "0")
    assert _run(gw.reconcile()) is True
    assert spare.removed is True


def test_a_spare_is_started_with_everything_a_sandbox_gets(gateway, monkeypatch):
    """Same image, credentials, limits and labels — the name is the only
    difference, because it is the only one Docker lets us change later."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _fill_pool(gateway)
    (call,) = fake.containers.run_calls
    assert call["image"] == IMAGE
    spare_id = call["name"].removeprefix("agnes-kaisbx-spare-")
    assert gw.SANDBOX_ID_RE.match(spare_id)
    assert call["labels"] == {
        "agnes.kai-sandbox": "1",
        "agnes.kai-sandbox.id": spare_id,
        "agnes.kai-sandbox.scope": gw._cfg().scope,
    }
    assert call["mem_limit"] == "1g" and call["nano_cpus"] == 1_000_000_000 and call["pids_limit"] == 512
    assert call["security_opt"] == ["no-new-privileges:true"] and call["tmpfs"] == {"/tmp": ""}
    assert "BEGIN CERTIFICATE" in call["environment"]["KAI_POD_TLS_CERT"]


def test_another_gateways_spares_are_never_touched(gateway, monkeypatch):
    """Several stacks share one daemon; the scope label keeps each pool its
    own, exactly as it keeps each stack's sandboxes its own."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    theirs = FakeContainer(
        fake,
        "agnes-kaisbx-spare-kai" + "c" * 12,
        {
            "environment": {},
            "network": NETWORK,
            "labels": {"agnes.kai-sandbox": "1", "agnes.kai-sandbox.scope": "someone-else"},
        },
    )
    fake.containers.by_name[theirs.name] = theirs

    _run(gw.maintain_pool())  # ours is still empty, so this starts OUR spare
    assert theirs.removed is False
    assert len([c for c in fake.containers.run_calls]) == 1
    assert _run(gw.reconcile()) is True
    assert theirs.removed is False


# --- warm pool, review follow-ups (Copilot on #2462) -----------------------------


def test_a_spare_of_the_previous_image_is_never_adopted(gateway, monkeypatch, shared_credentials):
    """An image bump reaches this process as a container recreate, and reconcile
    leaves the pool alone — so without this rule the deployment would look
    applied while chats kept getting sandboxes built from the previous image,
    for as long as the pool's max age. Cold creates would already be on the new
    one.

    Enforced in both places a spare is looked at: the pass retires it, and a
    claim refuses it against the image id that pass recorded.
    """
    client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway)
    # The same mutable tag, re-pulled: the name did not change, the id did.
    fake.images.by_ref[IMAGE] = "sha256:" + "2" * 64

    _run(gw.maintain_pool())
    assert spare.removed is True
    fresh = [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]
    assert len(fresh) == 1 and fresh[0].attrs["Image"] == "sha256:" + "2" * 64

    # And the claim refuses one that slipped past a pass — the image id it
    # checks against is the one the pass recorded, so a spare whose image
    # changed under it is removed on the spot rather than handed over.
    stale = fresh[0]
    stale_id = gw._spare_id(stale.name)
    _age_container(stale, 60.0)
    _run(gw.maintain_pool())
    stale.attrs["Image"] = "sha256:" + "9" * 64
    body = _create(client).json()
    assert stale.removed is True
    assert body["sandboxID"] != stale_id


def test_an_unresolvable_image_pauses_adoption_without_emptying_the_pool(gateway, monkeypatch, shared_credentials):
    """A lookup that failed is not a reason to destroy working containers — nor
    to hand one out. With no answer to "which image is current", the safe move
    is the one that is always correct: start a container."""
    client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway)
    spare_id = gw._spare_id(spare.name)  # the rename below takes it out of the name
    fake.images.by_ref.pop(IMAGE)

    _run(gw.maintain_pool())
    assert spare.removed is False  # kept
    assert _create(client).json()["sandboxID"] != spare_id  # but not adopted

    # It is adoptable again as soon as the image resolves.
    fake.images.by_ref[IMAGE] = spare.attrs["Image"]
    _run(gw.maintain_pool())
    assert _create(client).json()["sandboxID"] == spare_id


def test_reconcile_cannot_sweep_a_container_a_create_just_adopted(gateway, monkeypatch):
    """The sweep's grace period protects an in-flight COLD create by the
    container's age — and a spare is old on purpose, so an adopted one walks
    straight into it. The record has to exist from the moment of the rename.

    The window is real: `background_loop` runs reconcile while the app is
    already serving, so a create can land inside the sidecar's first pass.
    """
    client, _fake, _envd, state_dir = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway, age_s=600.0)

    swept: list[bool] = []
    real_healthy = gw._envd_healthy

    async def reconcile_mid_adoption(rec, cfg):
        # Exactly the gap: the rename has landed, the state file has not.
        if not swept:
            assert await gw.reconcile()
            swept.append(spare.removed)
        return await real_healthy(rec, cfg)

    monkeypatch.setattr(gw, "_envd_healthy", reconcile_mid_adoption)
    body = _create(client).json()

    assert swept == [False]  # reconcile saw the adoption and left it alone
    assert spare.removed is False
    assert json.loads((state_dir / f"{body['sandboxID']}.json").read_text())["container_id"] == spare.id


def test_a_failed_retirement_does_not_end_the_background_loop(gateway, monkeypatch):
    """`maintain_pool` and `reap_once` are the only things enforcing a deadline
    or maintaining a pool. One transient daemon error must not leave every
    sandbox running until the sidecar is next recreated."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    monkeypatch.setenv("KAI_SANDBOX_SPARE_MAX_AGE_S", "120")
    (spare,) = _fill_pool(gateway, age_s=300.0)

    def angry_remove(force=False):
        raise docker.errors.APIError("daemon said no", response=_Resp(500))

    spare.remove = angry_remove
    _run(gw.maintain_pool())  # must not raise
    assert spare.removed is False  # still there, and the next pass will retry

    spare.remove = lambda force=False: (
        setattr(spare, "removed", True),
        fake.containers.by_name.pop(spare.name, None),
    )
    _run(gw.maintain_pool())
    assert spare.removed is True


# --- warm pool, review follow-ups (Devin on #2462) -------------------------------


def test_a_spare_that_could_not_be_removed_still_counts_against_the_pool(gateway, monkeypatch):
    """A retirement that the daemon refuses leaves the container running and
    holding its memory. Counting the pool by what it could offer would start a
    replacement for it every pass — an operator's ceiling of N becoming N+1,
    N+2, … for as long as the daemon keeps refusing."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    monkeypatch.setenv("KAI_SANDBOX_SPARE_MAX_AGE_S", "120")
    (spare,) = _fill_pool(gateway, age_s=300.0)
    spare.remove = lambda force=False: (_ for _ in ()).throw(
        docker.errors.APIError("daemon said no", response=_Resp(500))
    )

    for _ in range(3):
        _run(gw.maintain_pool())

    live = [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]
    assert len(live) == 1 and live[0] is spare  # no replacements piled up behind it
    # and it is not offered either — the reason it was being retired stands
    assert gw._pool_cache["spares"] == []


def test_lowering_the_pool_size_sheds_the_excess(gateway, monkeypatch):
    """Otherwise the spares an operator just decided they did not want sit
    there until age retirement, six hours over the ceiling they set."""
    _client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "3")
    spares = _fill_pool(gateway, 3)
    assert len([c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]) == 3

    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _run(gw.maintain_pool())

    left = [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]
    assert len(left) == 1
    # Shed from the oldest end: what stays is the capacity that will last
    # longest before age retirement takes it.
    assert left[0] is spares[-1]
    assert gw._pool_cache["spares"] == [left[0].name]


def test_reconcile_cannot_sweep_between_the_rename_and_the_record(gateway, monkeypatch):
    """The claim renames in a worker thread; the create's coroutine resumes
    later, and the loop is free to run the reconcile task in between. So the
    record has to be written in that same thread, not once it returns."""
    _client, _fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    (spare,) = _fill_pool(gateway, age_s=600.0)
    cfg = gw._cfg()

    rec = gw._claim_spare(cfg)  # exactly what the thread does, nothing after it
    assert rec is not None
    assert gw._registry.get(rec.id) is rec  # registered before it returned
    assert _run(gw.reconcile()) is True
    assert spare.removed is False


def test_the_pool_can_never_be_the_reason_a_create_fails(gateway, monkeypatch, shared_credentials):
    """A cleanup nobody asked for must not turn POST /sandboxes into a 500.

    `_remove_container` suppresses only `NotFound`, and the claim path retires
    spares it refuses. The loop already catches `APIError`; a bare
    `DockerException` — an unreachable daemon, a transport error — is not one,
    and used to escape the claim entirely.
    """
    client, _fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    monkeypatch.setenv("KAI_SANDBOX_SPARE_MAX_AGE_S", "120")
    (spare,) = _fill_pool(gateway, age_s=300.0)  # past its age: the claim will retire it
    spare.remove = lambda force=False: (_ for _ in ()).throw(docker.errors.DockerException("daemon unreachable"))

    r = _create(client)
    assert r.status_code == 201  # a cold start, not a 500
    assert r.json()["sandboxID"] != gw._spare_id(spare.name)


def test_a_pool_that_raises_outright_still_lets_a_create_through(gateway, monkeypatch, shared_credentials):
    """The boundary of last resort: whatever the pool cannot handle, a create
    still starts its own container — which is what a deployment without a pool
    does anyway."""
    client, fake, _envd, _state = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _fill_pool(gateway)
    monkeypatch.setattr(gw, "_claim_spare", lambda cfg: (_ for _ in ()).throw(RuntimeError("pool exploded")))

    r = _create(client)
    assert r.status_code == 201
    assert fake.containers.run_calls[-1]["name"] == "agnes-kaisbx-" + r.json()["sandboxID"]


# --- the sidecar's own logs ------------------------------------------------------


@pytest.fixture
def _fresh_logging(monkeypatch, capsys):
    """Let a test run the entrypoint's real logging setup and read back what
    landed on the process's stderr — the stream `docker logs` shows.

    `setup_logging` is process-global and idempotent, and pytest's own startup
    has already called it, so the flag has to be reset for a second call to do
    anything. The root logger is then put back exactly as it was: the handler
    this installs holds a reference to pytest's capture object, which no other
    test in this worker may inherit.

    Yields a reader for the JSON lines written so far. Not a StringIO swapped
    in for `sys.stderr`: pytest re-assigns that name when it resumes capturing
    between the setup and call phases, so a handler built in the test body
    would bind to pytest's object anyway and the swap would only hide where
    the line really went.
    """
    import app.logging_config as lc

    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    saved_access = logging.getLogger("uvicorn.access").level
    monkeypatch.setattr(lc, "_CONFIGURED", False)
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    try:
        yield lambda: [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    finally:
        lc._CONFIGURED = True
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
        logging.getLogger("uvicorn.access").setLevel(saved_access)


def test_the_gateways_log_lines_reach_the_stream(gateway, _fresh_logging):
    """The regression this exists for: `python -m services.apps_runner` used to
    call `uvicorn.run` with no logging configured at all, and uvicorn's own
    dictConfig only ever touches its `uvicorn*` loggers. The root logger kept
    its bare default, so every INFO line the gateway writes — the whole
    create/pause/reap trail — was dropped and `docker logs` showed the access
    log and nothing else.
    """
    from services.apps_runner import __main__ as entrypoint

    client, *_ = gateway
    entrypoint.configure_logging()
    body = _create(client).json()

    lines = _fresh_logging()
    created = [line for line in lines if line["message"].startswith(f"kai-sandbox {body['sandboxID']}: created")]
    assert created, lines
    assert created[0]["severity"] == "INFO"
    assert created[0]["logger"] == "services.apps_runner.kai_sandbox_gateway"
    # Named the way the rest of the fleet's lines are, so one log view covers
    # the sidecar too (`_derive_slug` resolves to this whether the module runs
    # as `__main__` under `-m` or is imported under its dotted name).
    assert created[0]["service"] == "apps_runner"


def test_the_sidecar_answers_to_log_level(gateway, _fresh_logging, monkeypatch):
    """LOG_LEVEL, the same var as every other Agnes process — not a level
    hardcoded at the entrypoint."""
    from services.apps_runner import __main__ as entrypoint

    client, *_ = gateway
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    entrypoint.configure_logging()
    _create(client)
    assert not [line for line in _fresh_logging() if ": created" in line["message"]]
    assert logging.getLogger().level == logging.WARNING


def test_the_entrypoint_keeps_uvicorn_from_reconfiguring_logging(monkeypatch):
    """`uvicorn.run` must be called with `log_config=None`. Uvicorn otherwise
    runs its own dictConfig from inside `run()` — after ours — and takes its
    loggers back off the root handler, undoing the level and the JSON format
    the entrypoint just installed. That undo is invisible in any test that
    calls `configure_logging` directly, hence this one.
    """
    from services.apps_runner import __main__ as entrypoint

    calls: list[dict] = []
    monkeypatch.setattr(entrypoint, "configure_logging", lambda: None)
    monkeypatch.setattr(entrypoint.uvicorn, "run", lambda app, **kw: calls.append(kw))
    entrypoint.main()
    assert calls == [{"host": "0.0.0.0", "port": 8600, "log_config": None}]


def _set_cap(tmp_path, value):
    state = tmp_path / "app-state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(f"chat:\n  kai_max_total_sandboxes: {value}\n")


def _create_paused(client, fake, paused_at):
    sid = _create(client, timeout=1).json()["sandboxID"]
    _run(gw.reap_once(paused_at))
    assert fake.containers.by_name["agnes-kaisbx-" + sid].status == "paused"
    return sid


def _names(fake):
    return set(fake.containers.by_name)


def test_default_cap_matches_the_chat_config_default():
    from app.chat.config import ChatConfig

    assert gw.DEFAULT_MAX_TOTAL_SANDBOXES == ChatConfig().kai_max_total_sandboxes


def test_cap_reads_the_shared_overlay_on_every_call_without_a_restart(gateway, tmp_path):
    assert gw._cfg().max_total_sandboxes == gw.DEFAULT_MAX_TOTAL_SANDBOXES
    _set_cap(tmp_path, 5)
    assert gw._cfg().max_total_sandboxes == 5
    _set_cap(tmp_path, 12)
    assert gw._cfg().max_total_sandboxes == 12
    _set_cap(tmp_path, 0)
    assert gw._cfg().max_total_sandboxes == 0


@pytest.mark.parametrize("raw", ["-1", "'many'", "true", "[1]", "3.5", "null"])
def test_a_malformed_cap_falls_back_to_the_default(gateway, tmp_path, raw):
    _set_cap(tmp_path, raw)
    assert gw._cfg().max_total_sandboxes == gw.DEFAULT_MAX_TOTAL_SANDBOXES


def test_an_unreadable_overlay_keeps_the_last_good_cap(gateway, tmp_path):
    _set_cap(tmp_path, 7)
    assert gw._cfg().max_total_sandboxes == 7
    (tmp_path / "app-state" / "instance.yaml").write_text("chat: [unclosed\n  - : :")
    assert gw._cfg().max_total_sandboxes == 7
    (tmp_path / "app-state" / "instance.yaml").unlink()
    assert gw._cfg().max_total_sandboxes == gw.DEFAULT_MAX_TOTAL_SANDBOXES


def test_create_at_the_cap_evicts_the_least_recently_paused_sandbox(gateway, tmp_path, shared_credentials):
    client, fake, _envd, state_dir = gateway
    _set_cap(tmp_path, 3)
    now = time.time()
    oldest = _create_paused(client, fake, now + 10)
    middle = _create_paused(client, fake, now + 20)
    newest = _create_paused(client, fake, now + 30)

    r = _create(client)
    assert r.status_code == 201, r.text
    fresh = r.json()["sandboxID"]

    assert _names(fake) == {"agnes-kaisbx-" + s for s in (middle, newest, fresh)}
    assert not (state_dir / f"{oldest}.json").exists()
    assert client.post(f"/e2b/sandboxes/{oldest}/connect", headers=AUTH).status_code == 404
    assert client.get(f"/e2b/sandboxes/{middle}", headers=AUTH).json()["state"] == "paused"


def test_a_running_sandbox_is_never_evicted_and_a_full_host_refuses_the_create(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 2)
    first = _create(client).json()["sandboxID"]
    second = _create(client).json()["sandboxID"]

    r = _create(client)
    assert r.status_code == 503
    assert r.json()["code"] == 503 and "capacity" in r.json()["message"]
    assert _names(fake) == {"agnes-kaisbx-" + first, "agnes-kaisbx-" + second}
    assert len(fake.containers.run_calls) == 2
    assert all(c.status == "running" and not c.removed for c in fake.containers.by_name.values())


def test_eviction_skips_running_sandboxes_and_takes_paused_ones_oldest_first(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 3)
    now = time.time()
    _create_paused(client, fake, now + 10)
    running = _create(client).json()["sandboxID"]
    new_paused = _create_paused(client, fake, now + 30)

    d = _create(client).json()["sandboxID"]
    assert _names(fake) == {"agnes-kaisbx-" + s for s in (running, new_paused, d)}
    e = _create(client).json()["sandboxID"]
    assert _names(fake) == {"agnes-kaisbx-" + s for s in (running, d, e)}
    assert _create(client).status_code == 503


def test_resuming_a_paused_sandbox_at_the_cap_evicts_nothing(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 2)
    now = time.time()
    paused = _create_paused(client, fake, now + 10)
    other = _create(client).json()["sandboxID"]

    r = client.post(f"/e2b/sandboxes/{paused}/connect", json={"timeout": 3600}, headers=AUTH)
    assert r.status_code == 201 and r.json()["state"] == "running"
    assert _names(fake) == {"agnes-kaisbx-" + paused, "agnes-kaisbx-" + other}


def test_the_reaper_trims_paused_sandboxes_down_to_a_lowered_cap(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    now = time.time()
    ids = [_create_paused(client, fake, now + 10 * (i + 1)) for i in range(4)]
    _set_cap(tmp_path, 2)

    _run(gw.reap_once(now + 100))

    assert _names(fake) == {"agnes-kaisbx-" + s for s in ids[2:]}


def test_the_reaper_never_trims_a_running_sandbox(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    running = [_create(client).json()["sandboxID"] for _ in range(3)]
    _set_cap(tmp_path, 1)

    _run(gw.reap_once())

    assert _names(fake) == {"agnes-kaisbx-" + s for s in running}


def test_a_cap_of_zero_disables_the_limit(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 0)
    for _ in range(4):
        assert _create(client).status_code == 201
    _run(gw.reap_once())
    assert len(fake.containers.by_name) == 4


def test_concurrent_creates_at_the_cap_do_not_overshoot_it(gateway, tmp_path, shared_credentials):
    import httpx

    from services.apps_runner import api

    client, fake, *_ = gateway
    _set_cap(tmp_path, 3)
    now = time.time()
    for i in range(3):
        _create_paused(client, fake, now + 10 * (i + 1))

    async def burst():
        transport = httpx.ASGITransport(app=api.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gw") as c:
            body = {"templateID": "kai", "timeout": 3600, "metadata": {}}
            return await asyncio.gather(*(c.post("/e2b/sandboxes", json=body, headers=AUTH) for _ in range(3)))

    responses = _run(burst())

    assert [r.status_code for r in responses] == [201, 201, 201]
    assert len(fake.containers.by_name) == 3
    assert all(c.status == "running" for c in fake.containers.by_name.values())


def test_eviction_is_logged_with_the_sandbox_and_the_cap(gateway, tmp_path, caplog, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 1)
    victim = _create_paused(client, fake, time.time() + 10)
    with caplog.at_level(logging.INFO, logger=gw.logger.name):
        assert _create(client).status_code == 201
    assert any(
        victim in r.getMessage() and "evicted" in r.getMessage() and "1" in r.getMessage() for r in caplog.records
    )


def test_readyz_reports_parked_and_running_counts_against_the_cap(gateway, tmp_path, shared_credentials):
    client, fake, *_ = gateway
    _set_cap(tmp_path, 9)
    _create_paused(client, fake, time.time() + 10)
    _create(client)
    assert client.get("/e2b/readyz").json()["sandboxes"] == {
        "running": 1,
        "paused": 1,
        "stopped": 0,
        "spares": 0,
        "max_total": 9,
    }


def _spares(fake):
    return [c for c in fake.containers.by_name.values() if c.name.startswith("agnes-kaisbx-spare-")]


def test_warm_spares_stay_within_the_cap(gateway, tmp_path, monkeypatch, shared_credentials):
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "3")
    _set_cap(tmp_path, 3)
    for _ in range(2):
        assert _create(client).status_code == 201
    for _ in range(4):
        _run(gw.maintain_pool())
    assert len(_spares(fake)) == 1


def test_a_lowered_cap_sheds_warm_spares(gateway, tmp_path, monkeypatch, shared_credentials):
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "3")
    for _ in range(3):
        _run(gw.maintain_pool())
    assert len(_spares(fake)) == 3
    _set_cap(tmp_path, 1)
    _run(gw.maintain_pool())
    assert len(_spares(fake)) == 1
    assert _create(client).status_code == 201
    _run(gw.maintain_pool())
    assert _spares(fake) == []


def test_a_transient_read_failure_does_not_pin_a_stale_cap(gateway, tmp_path, monkeypatch):
    _set_cap(tmp_path, 7)
    assert gw._cfg().max_total_sandboxes == 7
    _set_cap(tmp_path, 12)
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("denied")))
    assert gw._cfg().max_total_sandboxes == 7
    monkeypatch.setattr(Path, "read_text", real_read)
    assert gw._cfg().max_total_sandboxes == 12


def test_readiness_counts_a_spare_the_pool_just_started(gateway, monkeypatch):
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _run(gw.maintain_pool())
    assert len(_spares(fake)) == 1
    assert client.get("/e2b/readyz").json()["sandboxes"]["spares"] == 1


def _set_stop_after(tmp_path, value):
    state = tmp_path / "app-state"
    state.mkdir(exist_ok=True)
    (state / "instance.yaml").write_text(f"chat:\n  kai_stop_paused_after_s: {value}\n")


def test_default_stop_delay_matches_the_chat_config_default():
    from app.chat.config import ChatConfig

    assert gw.DEFAULT_STOP_PAUSED_AFTER_S == ChatConfig().kai_stop_paused_after_s


def test_a_paused_sandbox_is_stopped_after_the_delay_and_connect_starts_it(gateway, tmp_path):
    client, fake, _envd, state_dir = gateway
    _set_stop_after(tmp_path, 600)
    sb = _create(client, timeout=1).json()
    sid = sb["sandboxID"]
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    container_id = container.id
    now = time.time() + 5
    _run(gw.reap_once(now))
    assert container.status == "paused"

    _run(gw.reap_once(now + 300))
    assert container.status == "paused"

    _run(gw.reap_once(now + 700))
    assert container.status == "exited"
    assert json.loads((state_dir / f"{sid}.json").read_text())["state"] == "stopped"
    assert client.get(f"/e2b/sandboxes/{sid}", headers=AUTH).json()["state"] == "paused"
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 502
    assert client.get("/e2b/readyz").json()["sandboxes"]["stopped"] == 1

    r = client.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 3600}, headers=AUTH)
    assert r.status_code == 201, r.text
    assert r.json()["state"] == "running"
    assert r.json()["envdAccessToken"] == sb["envdAccessToken"]
    assert container.status == "running" and container.id == container_id
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 204


def test_zero_keeps_a_paused_sandbox_paused(gateway, tmp_path):
    client, fake, _envd, _state_dir = gateway
    _set_stop_after(tmp_path, 0)
    sid = _create(client, timeout=1).json()["sandboxID"]
    now = time.time() + 5
    _run(gw.reap_once(now))
    _run(gw.reap_once(now + 86400))
    assert fake.containers.by_name["agnes-kaisbx-" + sid].status == "paused"


def test_a_stopped_sandbox_is_still_removed_at_the_paused_max_age(gateway, tmp_path, monkeypatch):
    client, fake, _envd, state_dir = gateway
    _set_stop_after(tmp_path, 60)
    monkeypatch.setenv("KAI_SANDBOX_PAUSED_MAX_AGE_S", "1000")
    sid = _create(client, timeout=1).json()["sandboxID"]
    now = time.time() + 5
    _run(gw.reap_once(now))
    _run(gw.reap_once(now + 100))
    assert fake.containers.by_name["agnes-kaisbx-" + sid].status == "exited"
    _run(gw.reap_once(now + 2000))
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name
    assert not (state_dir / f"{sid}.json").exists()


def test_a_paused_sandbox_a_daemon_restart_left_exited_is_kept_and_started_on_connect(gateway):
    client, fake, _envd, state_dir = gateway
    sb = _create(client, timeout=1).json()
    sid = sb["sandboxID"]
    _run(gw.reap_once(time.time() + 5))
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    container.status = "exited"
    gw.reset_state()

    assert _run(gw.reconcile()) is True
    assert "agnes-kaisbx-" + sid in fake.containers.by_name
    assert container.status == "exited"

    r = client.post(f"/e2b/sandboxes/{sid}/connect", json={"timeout": 3600}, headers=AUTH)
    assert r.status_code == 201, r.text
    assert container.status == "running"
    assert client.get("/e2b/health", headers=_data_headers(sb)).status_code == 204


def test_a_running_sandbox_whose_container_exited_is_still_removed(gateway):
    client, fake, _envd, state_dir = gateway
    sid = _create(client).json()["sandboxID"]
    fake.containers.by_name["agnes-kaisbx-" + sid].status = "exited"
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name


def test_a_stopped_sandbox_that_will_not_start_is_removed_and_answers_404(gateway, tmp_path, monkeypatch):
    client, fake, _envd, state_dir = gateway
    _set_stop_after(tmp_path, 60)
    sid = _create(client, timeout=1).json()["sandboxID"]
    now = time.time() + 5
    _run(gw.reap_once(now))
    _run(gw.reap_once(now + 100))
    container = fake.containers.by_name["agnes-kaisbx-" + sid]

    def _broken_start():
        raise docker.errors.APIError("cannot start", response=_Resp(500))

    monkeypatch.setattr(container, "start", _broken_start)
    assert client.post(f"/e2b/sandboxes/{sid}/connect", headers=AUTH).status_code == 404
    assert "agnes-kaisbx-" + sid not in fake.containers.by_name
    assert not (state_dir / f"{sid}.json").exists()


def test_capacity_evicts_a_stopped_sandbox_like_a_paused_one(gateway, tmp_path, shared_credentials):
    client, fake, _envd, _state_dir = gateway
    (tmp_path / "app-state").mkdir(exist_ok=True)
    (tmp_path / "app-state" / "instance.yaml").write_text(
        "chat:\n  kai_max_total_sandboxes: 2\n  kai_stop_paused_after_s: 60\n"
    )
    now = time.time() + 5
    oldest = _create_paused(client, fake, now)
    _run(gw.reap_once(now + 100))
    assert fake.containers.by_name["agnes-kaisbx-" + oldest].status == "exited"
    _create(client)
    assert _create(client).status_code == 201
    assert "agnes-kaisbx-" + oldest not in fake.containers.by_name


def test_a_failed_stop_pauses_again_and_retries_on_the_next_pass(gateway, tmp_path, monkeypatch):
    client, fake, _envd, state_dir = gateway
    _set_stop_after(tmp_path, 60)
    sid = _create(client, timeout=1).json()["sandboxID"]
    now = time.time() + 5
    _run(gw.reap_once(now))
    container = fake.containers.by_name["agnes-kaisbx-" + sid]
    paused_at = json.loads((state_dir / f"{sid}.json").read_text())["paused_at"]
    real_stop = container.stop

    def _stop_once(timeout=None):
        monkeypatch.setattr(container, "stop", real_stop)
        raise docker.errors.APIError("stop refused", response=_Resp(500))

    monkeypatch.setattr(container, "stop", _stop_once)
    _run(gw.reap_once(now + 100))
    assert container.status == "paused"
    assert gw._registry[sid].state == "paused"
    assert gw._registry[sid].paused_at == paused_at

    _run(gw.reap_once(now + 105))
    assert container.status == "exited"
    assert json.loads((state_dir / f"{sid}.json").read_text())["state"] == "stopped"
