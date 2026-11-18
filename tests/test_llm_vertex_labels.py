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


def _labels_with(monkeypatch, config, public_url, project):
    import app.instance_config as instance_config
    import app.switches as switches
    import src.llm_vertex_labels as vertex_labels

    def get_value(*path, default=None):
        node = config
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        return default if node is None else node

    monkeypatch.setattr(switches, "switch_value", lambda name: name == vertex_labels.SWITCH)
    monkeypatch.setattr(instance_config, "get_value", get_value)
    monkeypatch.setattr(instance_config, "get_public_url", lambda: public_url)
    monkeypatch.setattr(vertex_labels, "_gcp_project", project)
    return vertex_labels.request_labels("chat")


def test_instance_label_resolution_order_and_fixed_labels(monkeypatch):
    on_gce = ("acme-prod", "123456789012")
    config = {
        "ai": {"vertex": {"request_labels": {"agnes_instance": "override", "gcp_project_id": "spoof", "team": "x"}}},
        "instance": {"slug": "acme"},
        "product_events": {"instance_slug": "legacy"},
    }
    assert _labels_with(monkeypatch, config, "https://agnes.acme.example", on_gce) == {
        "agnes_instance": "override",
        "agnes_workload": "chat",
        "agnes_hostname": "agnes-acme-example",
        "gcp_project_id": "acme-prod",
        "gcp_project_number": "123456789012",
        "team": "x",
    }
    del config["ai"]
    assert _labels_with(monkeypatch, config, "https://agnes.acme.example", on_gce)["agnes_instance"] == "acme"
    config["instance"]["slug"] = "Not A Slug"
    assert _labels_with(monkeypatch, config, "https://agnes.acme.example", on_gce)["agnes_instance"] == "legacy"
    del config["product_events"]
    assert _labels_with(monkeypatch, config, "https://agnes.acme.example", (None, None)) == {
        "agnes_instance": "agnes-acme-example",
        "agnes_workload": "chat",
        "agnes_hostname": "agnes-acme-example",
    }
    assert _labels_with(monkeypatch, {}, "http://localhost:8000", (None, None)) == {"agnes_workload": "chat"}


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
