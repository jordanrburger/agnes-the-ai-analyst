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
VERTEX_KEYWORDS = {"vertexai", "enterprise"}
GENAI_CLIENT = "genai.Client"

MODULE = "<module>"

ALLOWED: dict[tuple[str, str, str], str] = {
    ("connectors/llm/vertex_provider.py", "create_vertex_client", "AnthropicVertex"): "labelled HTTP client",
    ("connectors/llm/vertex_provider.py", "create_async_vertex_client", "AsyncAnthropicVertex"): "labelled HTTP client",
    ("connectors/llm/vertex_provider.py", MODULE, "vertex_api_base"): "definition",
    ("connectors/llm/vertex_provider.py", "vertex_api_base", VERTEX_URL_LITERAL): "the one place hosts are built",
    ("connectors/llm/vertex_provider.py", "_vertex_client_kwargs", "vertex_api_base"): "multi-region base URL",
    ("connectors/llm/runtime.py", "_build_vertex", VERTEX_GENAI): "Gemini on Vertex runs as VertexLabelledGoogleModel",
    ("connectors/llm/runtime.py", "_build_google", VERTEX_GENAI): "labels follow the client's actual vertexai flag",
    ("connectors/llm/runtime.py", "_build_vertex", GENAI_CLIENT): "Gemini on Vertex runs as VertexLabelledGoogleModel",
    ("connectors/llm/runtime.py", "_build_google", GENAI_CLIENT): "labels follow the client's actual vertexai flag",
    ("app/api/broker_vertex.py", MODULE, "vertex_api_base"): "import",
    ("app/api/broker_vertex.py", MODULE, "vertex_upstream_base"): "definition",
    ("app/api/broker_vertex.py", "vertex_upstream_base", "vertex_api_base"): "delegates to the shared host builder",
    ("app/api/broker.py", MODULE, "vertex_upstream_base"): "import",
    ("app/api/broker.py", "_anthropic_forward", "vertex_upstream_base"): "the forward sets X-Vertex-AI-Labels",
    ("app/chat/copilot_providers.py", "_endpoint", "vertex_api_base"): "OpenAI-wire Vertex endpoint, unlabelled",
    ("src/personal_agent/model_client.py", "call_messages", "AnthropicVertex"): "type-name check, builds nothing",
    ("src/workflows/watcher.py", "_call_model", "AnthropicVertex"): "type-name check, builds nothing",
}


class _VertexSites(ast.NodeVisitor):
    def __init__(self, docstrings: set[int], aliases: dict[str, str]) -> None:
        self.docstrings = docstrings
        self.scope = [MODULE]
        self.aliases = aliases
        self.found: set[tuple[str, str]] = set()

    def _add(self, site: str) -> None:
        self.found.add((self.scope[-1], site))

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.name in RAW_VERTEX_URLS:
            self._add(node.name)
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
            self._add(node.attr)
        elif node.attr == "Client" and isinstance(node.value, ast.Name) and node.value.id == "genai":
            self._add(GENAI_CLIENT)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        name = self.aliases.get(node.id, node.id)
        if name in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS | {GENAI_CLIENT}:
            self._add(name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
                self._add(alias.name)
            elif alias.name == "Client" and (node.module or "").endswith("genai"):
                self._add(GENAI_CLIENT)
                self.aliases[alias.asname or alias.name] = GENAI_CLIENT

    def visit_Constant(self, node: ast.Constant) -> None:
        if not isinstance(node.value, str) or id(node) in self.docstrings:
            return
        if node.value in CLIENT_CONSTRUCTORS:
            self._add(node.value)
        elif node.value in VERTEX_KEYWORDS:
            self._add(VERTEX_GENAI)
        elif VERTEX_HOST in node.value and GOOGLE_API_DOMAIN in node.value:
            self._add(VERTEX_URL_LITERAL)

    def visit_Call(self, node: ast.Call) -> None:
        if any(
            kw.arg in VERTEX_KEYWORDS and not (isinstance(kw.value, ast.Constant) and kw.value.value is False)
            for kw in node.keywords
        ):
            self._add(VERTEX_GENAI)
        self.generic_visit(node)


def _docstring_nodes(tree: ast.AST) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }


def _reference_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    tracked = CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS | {GENAI_CLIENT}
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname and alias.name in tracked
    }
    assignments = [
        (target.id, _reference_name(node.value))
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    ]
    changed = True
    while changed:
        changed = False
        for target, source in assignments:
            canonical = aliases.get(source or "", source)
            if canonical in tracked and aliases.get(target) != canonical:
                aliases[target] = canonical
                changed = True
    return aliases


def _vertex_sites(path: Path) -> set[tuple[str, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    visitor = _VertexSites(_docstring_nodes(tree), _import_aliases(tree))
    visitor.visit(tree)
    return visitor.found


def test_every_vertex_client_is_built_where_labels_are_attached():
    unexpected = sorted(
        f"{rel}: {function}: {site}"
        for root in SCAN_ROOTS
        for path in (REPO_ROOT / root).rglob("*.py")
        for rel in [path.relative_to(REPO_ROOT).as_posix()]
        for function, site in _vertex_sites(path)
        if (rel, function, site) not in ALLOWED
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
    decoded = json.loads(base64.b64decode(encode_header(labels)[HEADER]))
    assert decoded == labels
    assert build_labels(None, "chat", {"agnes_workload": "x"}) == {"agnes_workload": "chat"}
    assert encode_header(build_labels("", None, {"9bad": "x"})) == {}
