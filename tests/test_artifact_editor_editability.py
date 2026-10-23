import json
from pathlib import Path

import pytest

from src.artifacts.editor_editability import editor_editability

CASES = json.loads((Path(__file__).parent / "fixtures" / "artifact_editor_editability.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_matches_shared_fixture(case):
    assert editor_editability(case["markdown"]) == (case["editable"], case["reason"])
