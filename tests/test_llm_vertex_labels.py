import base64
import json
import re
from pathlib import Path

from src.llm_vertex_labels import HEADER, OBSERVABILITY_HEADER_PREFIX, build_labels, encode_headers

REPO_ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("app", "src", "connectors", "services", "cli")
VERTEX_CALL_SITE = re.compile(
    r"AnthropicVertex\s*\(|(?:vertexai|enterprise)\s*=\s*True|genai(?:\.client)?\.Client\s*\("
    r"|from google\.genai(?:\.client)? import [^\n]*\bClient\b|https://[^\s\"']*aiplatform"
)
ALLOWED = {
    "connectors/llm/vertex_provider.py": "the shared client factory, whose HTTP client sets the label headers",
    "connectors/llm/runtime.py": "Gemini clients, built as VertexLabelledGoogleModel when on Vertex",
}


def test_vertex_clients_are_built_only_where_labels_are_attached():
    offenders = sorted(
        rel
        for root in SCAN_ROOTS
        for path in (REPO_ROOT / root).rglob("*.py")
        for rel in [path.relative_to(REPO_ROOT).as_posix()]
        if rel not in ALLOWED and VERTEX_CALL_SITE.search(path.read_text(encoding="utf-8"))
    )
    assert not offenders, (
        "A Vertex client or URL outside the labelled call sites; build Claude clients with "
        "connectors.llm.vertex_provider.create_vertex_client / create_async_vertex_client so every call "
        f"carries the Vertex label headers: {offenders}"
    )


def test_labels_are_cleaned_to_what_vertex_accepts():
    labels = build_labels(
        "Agnes.Example.COM",
        "chat",
        {
            "Cost Center": "Data/Eng",
            "9team": "x",
            "empty": "  ",
            "k" * 80: "v" * 80,
            "agnes_workload": "spoof",
            "Agnes_Workload ": "spoof",
        },
    )
    assert labels == {
        "agnes_instance": "agnes-example-com",
        "agnes_workload": "chat",
        "cost_center": "data-eng",
        "k" * 63: "v" * 63,
    }
    headers = encode_headers(labels)
    assert json.loads(base64.b64decode(headers.pop(HEADER))) == labels
    assert headers == {f"{OBSERVABILITY_HEADER_PREFIX}{key}": value for key, value in labels.items()}
    assert build_labels(None, "chat", {"agnes_workload": "x"}) == {"agnes_workload": "chat"}
    assert encode_headers(build_labels("", None, {"9bad": "x"})) == {}


def _labels_with(monkeypatch, tmp_path, overlay, public_url, project):
    import yaml

    import app.instance_config as instance_config
    import config.loader as config_loader
    import src.llm_vertex_labels as vertex_labels

    static_dir = tmp_path / "config"
    static_dir.mkdir(exist_ok=True)
    state_dir = tmp_path / "data" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        **overlay,
        "server": {"public_url": public_url},
    }
    (state_dir / "instance.yaml").write_text(yaml.safe_dump(payload))
    monkeypatch.setattr(config_loader, "CONFIG_DIR", static_dir)
    monkeypatch.chdir(tmp_path)
    for name in ("_last_good_config", "_loaded_once", "_static_config_error", "_overlay_cache_fingerprint"):
        monkeypatch.setattr(instance_config, name, getattr(instance_config, name))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("STATE_DIR", raising=False)
    for name in ("PUBLIC_URL", "AGNES_BASE_URL", "SERVER_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(vertex_labels, "_gcp_project", project)
    instance_config.reset_cache()
    try:
        return vertex_labels.request_labels("chat")
    finally:
        instance_config.reset_cache()


def test_instance_label_resolution_order_and_fixed_labels(monkeypatch, tmp_path):
    on_gce = ("acme-prod", "123456789012")
    config = {
        "ai": {"vertex": {"request_labels": {"agnes_instance": "override", "gcp_project_id": "spoof", "team": "x"}}},
        "instance": {"slug": "acme"},
        "product_events": {"instance_slug": "legacy"},
    }
    host = "https://agnes.acme.example"
    assert _labels_with(monkeypatch, tmp_path, config, host, on_gce) == {
        "agnes_instance": "override",
        "agnes_workload": "chat",
        "agnes_hostname": "agnes-acme-example",
        "gcp_project_id": "acme-prod",
        "gcp_project_number": "123456789012",
        "team": "x",
    }
    del config["ai"]
    assert _labels_with(monkeypatch, tmp_path, config, host, on_gce)["agnes_instance"] == "acme"
    config["instance"]["slug"] = "Not A Slug"
    assert _labels_with(monkeypatch, tmp_path, config, host, on_gce)["agnes_instance"] == "legacy"
    del config["product_events"]
    assert _labels_with(monkeypatch, tmp_path, config, host, (None, None)) == {
        "agnes_instance": "agnes-acme-example",
        "agnes_workload": "chat",
        "agnes_hostname": "agnes-acme-example",
    }
    assert _labels_with(monkeypatch, tmp_path, {}, "http://localhost:8000", (None, None)) == {"agnes_workload": "chat"}


def test_fixed_labels_survive_the_label_cap():
    labels = build_labels(
        "acme",
        "chat",
        {f"k{index:02d}": "v" for index in range(40)},
        hostname="agnes.acme.example",
        gcp_project_id="acme-prod",
        gcp_project_number="1",
    )
    assert len(labels) == 32
    assert list(labels)[:5] == [
        "agnes_instance",
        "agnes_workload",
        "agnes_hostname",
        "gcp_project_id",
        "gcp_project_number",
    ]


def test_gcp_project_is_read_once_from_the_metadata_server(monkeypatch):
    import http.server
    import socket
    import threading

    import src.llm_vertex_labels as vertex_labels

    answers = {"/project/project-id": "acme-prod", "/project/numeric-project-id": "123456789012"}
    requests: list[str] = []

    class Metadata(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            body = answers.get(self.path, "").encode()
            flavor_ok = self.headers.get("Metadata-Flavor") == "Google"
            self.send_response(200 if body and flavor_ok else 404)
            self.send_header("Metadata-Flavor", "Google")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Metadata)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(vertex_labels, "METADATA_PROJECT_URL", f"http://127.0.0.1:{server.server_port}/project/")
        monkeypatch.setattr(vertex_labels, "_gcp_project", None)
        monkeypatch.setattr(vertex_labels, "_gcp_fetching", False)
        assert vertex_labels.gcp_project() == (None, None)
        for _ in range(100):
            if vertex_labels._gcp_project is not None:
                break
            threading.Event().wait(0.05)
        assert vertex_labels.gcp_project() == ("acme-prod", "123456789012")
        assert vertex_labels.gcp_project() == ("acme-prod", "123456789012")
        assert requests == ["/project/project-id", "/project/numeric-project-id"]
        answers["/project/project-id"] = "<html>not a project</html>"
        monkeypatch.setattr(vertex_labels, "_gcp_project", None)
        vertex_labels._fetch_gcp_project()
        assert vertex_labels._gcp_project == (None, None)
    finally:
        for thread in threading.enumerate():
            if thread.name == vertex_labels.METADATA_THREAD_NAME:
                thread.join(timeout=10)
        server.shutdown()
        server.server_close()

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    monkeypatch.setattr(vertex_labels, "METADATA_PROJECT_URL", f"http://127.0.0.1:{closed_port}/project/")
    monkeypatch.setattr(vertex_labels, "_gcp_project", None)
    vertex_labels._fetch_gcp_project()
    assert vertex_labels._gcp_project == (None, None)
    assert vertex_labels.gcp_project() == (None, None)


def test_a_label_failure_never_fails_the_call_and_a_caller_cannot_set_labels(monkeypatch):
    import httpx

    import src.llm_vertex_labels as vertex_labels

    sent: list[httpx.Headers] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers)
        return httpx.Response(200)

    spoofed = {HEADER: "spoofed", f"{OBSERVABILITY_HEADER_PREFIX}agnes_instance": "spoofed", "x-other": "kept"}
    client = httpx.Client(
        transport=httpx.MockTransport(upstream), event_hooks={"request": [vertex_labels.label_request]}
    )
    monkeypatch.setattr(vertex_labels, "request_labels", lambda workload=None: {"agnes_instance": "acme"})
    assert client.post("https://vertex.invalid/v1", headers=spoofed).status_code == 200
    assert json.loads(base64.b64decode(sent[-1][HEADER])) == {"agnes_instance": "acme"}
    assert sent[-1][f"{OBSERVABILITY_HEADER_PREFIX}agnes_instance"] == "acme"
    monkeypatch.undo()

    def broken(*args, **kwargs):
        raise RuntimeError("label building is broken")

    for name in ("build_labels", "encode_headers"):
        monkeypatch.setattr(vertex_labels, name, broken)
        assert client.post("https://vertex.invalid/v1", headers=spoofed).status_code == 200
        assert sent[-1]["x-other"] == "kept"
        assert HEADER not in sent[-1]
        assert f"{OBSERVABILITY_HEADER_PREFIX}agnes_instance" not in sent[-1]
        monkeypatch.undo()
    monkeypatch.setattr(vertex_labels, "label_headers", broken)
    assert client.post("https://vertex.invalid/v1", headers=spoofed).status_code == 200
    assert sent[-1]["x-other"] == "kept" and HEADER not in sent[-1]
    monkeypatch.undo()
    monkeypatch.setattr(vertex_labels, "request_labels", broken)
    assert vertex_labels.labelled_google_settings({"temperature": 0}) == {"temperature": 0}
    monkeypatch.undo()
    monkeypatch.setattr(vertex_labels, "build_labels", broken)
    assert vertex_labels.label_headers("chat") == {}
    assert vertex_labels.labelled_google_settings({"temperature": 0}) == {"temperature": 0}
