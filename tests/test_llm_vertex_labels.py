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
