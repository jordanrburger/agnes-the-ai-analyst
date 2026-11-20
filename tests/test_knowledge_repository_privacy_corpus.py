from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.knowledge_repository.privacy import classify, policy_from_bytes, policy_from_overlay

CORPUS = Path(__file__).parent / "fixtures" / "scout_privacy" / "privacy-corpus.json"
SCOUT_SHA256 = "4ddb622b56bd4adc2a3df46f76c8f26ef1f49d0db1f900f05d4fd140deec2611"
CASES = json.loads(CORPUS.read_text(encoding="utf-8"))


def test_the_corpus_is_scouts_canonical_one():
    assert hashlib.sha256(CORPUS.read_bytes()).hexdigest() == SCOUT_SHA256


@pytest.mark.parametrize("case", CASES, ids=[f"{c['path']}{'+overlay' if c['policy_overlay'] else ''}" for c in CASES])
def test_the_indexer_labels_every_corpus_case_as_scout_does(case):
    label = classify(case["path"], case["frontmatter_text"], policy_from_overlay(case["policy_overlay"]))
    assert label.to_json() == case["expected_label"]


def test_an_unreadable_policy_file_makes_every_note_private():
    label = classify("knowledge-base/topics/plain.md", "# Plain\n", policy_from_bytes(b"{not json"))
    assert (label.visibility, label.visibility_source) == ("private", "forced")


def test_the_policy_file_scout_writes_drives_the_folder_defaults():
    policy = json.dumps(
        {
            "local_only": {"always": [], "default": ["trading/**"], "sync_allow": []},
            "visibility_defaults": [{"glob": "knowledge-base/topics/billing/**", "visibility": "private"}],
            "shared_files": [],
        }
    ).encode()
    loaded = policy_from_bytes(policy)
    assert classify("knowledge-base/topics/billing/a.md", "# A\n", loaded).visibility == "private"
    assert classify("knowledge-base/personal/a.md", "# A\n", loaded).visibility == "normal"
    assert classify("trading/positions.md", None, loaded).local_only
    assert classify(".scout-cache/x.md", None, loaded).local_only
