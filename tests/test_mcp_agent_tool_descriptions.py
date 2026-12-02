import ast
import re
from pathlib import Path

_SOURCE = Path(__file__).resolve().parent.parent / "app/api/mcp/foundation_tools.py"


def _docstring(name: str) -> str:
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            doc = ast.get_docstring(node)
            assert doc, f"{name} lost its docstring"
            return re.sub(r"\s+", " ", doc)
    raise AssertionError(f"{name} not found")


def test_agent_list_does_not_claim_pat_or_sse_is_refused():
    doc = _docstring("agent_list")
    assert "rejects a PAT" not in doc
    assert "over the SSE transport" not in doc
    assert "only succeeds over the streamable-HTTP" not in doc
    assert "requires an interactive session" not in doc.lower()


def test_agent_list_states_what_works_and_what_is_refused():
    doc = _docstring("agent_list")
    assert "accepts an interactive session or a user PAT" in doc
    assert "refused for an agent-scoped PAT" in doc


