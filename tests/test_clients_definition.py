import ast
import pathlib

import pytest

from src.clients import CAPABILITIES, CLIENTS, STATES, client, client_ids


def test_every_client_declares_every_capability_with_a_known_state():
    for c in CLIENTS:
        assert set(c.capabilities) == set(CAPABILITIES), c.id
        assert set(c.capabilities.values()) <= set(STATES), c.id
        for cap, state in c.capabilities.items():
            if state != "supported":
                assert c.notes.get(cap), f"{c.id}.{cap} is {state} without a note"


def test_ids_are_stable_and_lookup_works():
    assert client_ids() == ("claude-code", "codex")
    assert client("codex").label == "Codex"
    with pytest.raises(KeyError):
        client("cursor")


def test_module_is_stdlib_only():
    tree = ast.parse(pathlib.Path("src/clients.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = (node.module if isinstance(node, ast.ImportFrom) else node.names[0].name) or ""
            assert not mod.startswith(("app", "cli", "src")), mod
