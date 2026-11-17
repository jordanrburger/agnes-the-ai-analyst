import ast
import base64
import json
from pathlib import Path

from src.llm_vertex_labels import HEADER, OBSERVABILITY_HEADER_PREFIX, build_labels, encode_header, encode_headers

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


TRACKED = CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS | {GENAI_CLIENT}


GENAI_MODULES = {"google.genai", "google.genai.client"}
GOOGLE_ROOT = "google"


def _module_paths(node: ast.AST, modules: dict[str, set[str]]) -> set[str]:
    if isinstance(node, ast.NamedExpr):
        return _module_paths(node.value, modules)
    if isinstance(node, ast.Name):
        if node.id in modules:
            return modules[node.id]
        return {"google.genai"} if node.id == "genai" else {node.id}
    if isinstance(node, ast.Attribute):
        return {f"{base}.{node.attr}" for base in _module_paths(node.value, modules)}
    return set()


def _is_genai_module(node: ast.AST, modules: dict[str, set[str]]) -> bool:
    return bool(_module_paths(node, modules) & GENAI_MODULES)


def _canonical(node: ast.AST, aliases: dict[str, set[str]], modules: dict[str, set[str]]) -> set[str]:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, set()) | ({node.id} & TRACKED)
    if isinstance(node, ast.Attribute):
        if node.attr in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
            return {node.attr}
        if node.attr == "Client" and _is_genai_module(node.value, modules):
            return {GENAI_CLIENT}
    return set()


def _target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for element in target.elts for name in _target_names(element)]
    return []


def _value_nodes(value: ast.AST) -> list[ast.AST]:
    if isinstance(value, (ast.Tuple, ast.List)):
        return [node for element in value.elts for node in _value_nodes(element)]
    if isinstance(value, ast.Starred):
        return _value_nodes(value.value)
    return [value]


def _assignment_pairs(tree: ast.AST) -> list[tuple[str, ast.AST]]:
    pairs: list[tuple[str, ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            pairs.extend((name, source) for name in _target_names(target) for source in _value_nodes(value))
    return pairs


def _google_paths(paths: set[str]) -> set[str]:
    return {path for path in paths if path == GOOGLE_ROOT or path.startswith(f"{GOOGLE_ROOT}.")}


def _bindings(tree: ast.AST) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    aliases: dict[str, set[str]] = {}
    modules: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound = alias.asname or alias.name
                qualified = f"{node.module}.{alias.name}"
                if alias.name in CLIENT_CONSTRUCTORS | RAW_VERTEX_URLS:
                    aliases.setdefault(bound, set()).add(alias.name)
                elif alias.name == "Client" and (node.module or "") in GENAI_MODULES | {"genai"}:
                    aliases.setdefault(bound, set()).add(GENAI_CLIENT)
                elif _google_paths({qualified}):
                    modules.setdefault(bound, set()).add(qualified)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _google_paths({alias.name}):
                    bound = alias.asname or alias.name.split(".", 1)[0]
                    modules.setdefault(bound, set()).add(alias.name if alias.asname else bound)
    pairs = _assignment_pairs(tree)
    changed = True
    while changed:
        changed = False
        for target, value in pairs:
            paths = _google_paths(_module_paths(value, modules)) - modules.get(target, set())
            if paths:
                modules.setdefault(target, set()).update(paths)
                changed = True
            new = _canonical(value, aliases, modules) - aliases.get(target, set())
            if new:
                aliases.setdefault(target, set()).update(new)
                changed = True
    return aliases, modules


class _VertexSites(ast.NodeVisitor):
    def __init__(self, docstrings: set[int], aliases: dict[str, set[str]], modules: dict[str, set[str]]) -> None:
        self.docstrings = docstrings
        self.aliases = aliases
        self.modules = modules
        self.scope = [MODULE]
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
        for site in _canonical(node, self.aliases, self.modules):
            self._add(site)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        for site in _canonical(node, self.aliases, self.modules):
            self._add(site)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            for site in self.aliases.get(alias.asname or alias.name, set()):
                self._add(site)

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


def _vertex_sites(path: Path) -> set[tuple[str, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    visitor = _VertexSites(_docstring_nodes(tree), *_bindings(tree))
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
    headers = encode_headers(labels)
    assert json.loads(base64.b64decode(headers.pop(HEADER))) == labels
    assert headers == {f"{OBSERVABILITY_HEADER_PREFIX}{key}": value for key, value in labels.items()}
    assert build_labels(None, "chat", {"agnes_workload": "x"}) == {"agnes_workload": "chat"}
    assert encode_header(build_labels("", None, {"9bad": "x"})) == {}
