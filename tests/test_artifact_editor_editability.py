import json
from pathlib import Path

import pytest

from src.artifacts.editor_editability import editor_editability

CASES = json.loads((Path(__file__).parent / "fixtures" / "artifact_editor_editability.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_matches_shared_fixture(case):
    markdown = case["markdown"] + case["repeat"][0] * case["repeat"][1] if "repeat" in case else case["markdown"]
    assert editor_editability(markdown) == (case["editable"], case["reason"])
