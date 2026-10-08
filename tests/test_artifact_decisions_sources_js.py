from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "artifact_decisions.js"


def test_the_draft_button_says_it_opens_a_form():
    source = JS.read_text()
    assert "Review and accept" in source
    assert "Use this draft" not in source


def test_the_draft_card_and_the_form_share_one_thread_renderer():
    source = JS.read_text()
    assert source.count("renderThreadDetail(") >= 3
    assert '"Based on "' in source
    assert '"From "' not in source


def test_the_thread_renderer_truncates_and_links():
    source = JS.read_text()
    body = source[source.index("function clip(") : source.index("async function loadThreads")]
    assert "300" in body and "thread.url" in body and "addressed in v" in body


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_script_parses():
    subprocess.run(["node", "--check", str(JS)], check=True)
