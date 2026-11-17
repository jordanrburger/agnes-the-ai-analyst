import ast
import base64
import json
from pathlib import Path

from src.llm_vertex_labels import HEADER, build_labels, encode_header

REPO_ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("app", "src", "connectors", "services", "cli")

CLIENT_CONSTRUCTORS = {"AnthropicVertex", "AsyncAnthropicVertex"}
RAW_VERTEX_URLS = {"vertex_api_base", "vertex_upstream_base"}
VERTEX_HOST = "aiplatform"
GOOGLE_API_DOMAIN = "googleapis.com"
VERTEX_URL_LITERAL = "Vertex URL literal"
VERTEX_GENAI = "genai.Client(vertexai=True)"

ALLOWED: dict[tuple[str, str], str] = {
    ("connectors/llm/vertex_provider.py", "AnthropicVertex"): "the shared factory attaches the label hook",
    ("connectors/llm/vertex_provider.py", "AsyncAnthropicVertex"): "the shared factory attaches the label hook",
    ("connectors/llm/vertex_provider.py", "vertex_api_base"): "definition and the factory's multi-region base URL",
    ("connectors/llm/vertex_provider.py", VERTEX_URL_LITERAL): "vertex_api_base builds the hosts",
    ("connectors/llm/runtime.py", VERTEX_GENAI): "Gemini on Vertex runs as VertexLabelledGoogleModel",
    ("app/api/broker_vertex.py", "vertex_api_base"): "defines vertex_upstream_base",
    ("app/api/broker_vertex.py", "vertex_upstream_base"): "definition",
    ("app/api/broker.py", "vertex_upstream_base"): "the broker sets X-Vertex-AI-Labels on its Vertex forward",
    ("app/chat/copilot_providers.py", "vertex_api_base"): "OpenAI-wire Vertex endpoint, listed as unlabelled",
}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }


def _vertex_sites(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = _docstring_nodes(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
            found.add(node.attr)
        elif isinstance(node, ast.Name) and node.id in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
            found.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            found.update(alias.name for alias in node.names if alias.name in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS)
        elif isinstance(node, ast.FunctionDef) and node.name in RAW_VERTEX_URLS:
            found.add(node.name)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and VERTEX_HOST in node.value
            and GOOGLE_API_DOMAIN in node.value
        ):
            found.add(VERTEX_URL_LITERAL)
        elif isinstance(node, ast.Call) and any(
            kw.arg == "vertexai" and isinstance(kw.value, ast.Constant) and kw.value.value is True
            for kw in node.keywords
        ):
            found.add(VERTEX_GENAI)
    return found


def test_every_vertex_client_is_built_where_labels_are_attached():
    unexpected = sorted(
        f"{rel}: {site}"
        for root in SCAN_ROOTS
        for path in (REPO_ROOT / root).rglob("*.py")
        for rel in [path.relative_to(REPO_ROOT).as_posix()]
        for site in _vertex_sites(path)
        if (rel, site) not in ALLOWED
    )
    assert not unexpected, (
        "A Vertex client or URL outside the labelled call sites; build Claude clients with "
        "connectors.llm.vertex_provider.create_vertex_client / create_async_vertex_client so every call "
        f"carries X-Vertex-AI-Labels: {unexpected}"
    )


def test_labels_are_cleaned_to_what_vertex_accepts():
    labels = build_labels(
        "Agnes.Example.COM",
        "chat",
        {"Cost Center": "Data/Eng", "9team": "x", "empty": "  ", "k" * 80: "v" * 80, "agnes_workload": "spoof"},
    )
    assert labels == {
        "agnes_instance": "agnes-example-com",
        "agnes_workload": "chat",
        "cost_center": "data-eng",
        "k" * 63: "v" * 63,
    }
    decoded = json.loads(base64.b64decode(encode_header(labels)[HEADER]))
    assert decoded == labels
    assert encode_header(build_labels("", None, {"9bad": "x"})) == {}
