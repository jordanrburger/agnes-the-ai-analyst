"""Unit tests for the two seams #2011's retroactive-cleanup fix hangs on:
``crawler.anonymize_path_prefix`` (derive an anonymize-marked scope's stored
folder prefix from the admin's REAL one) and ``acl_sync._anonymized_prefixes``
(the cleanup's batch wrapper around it).

Why these live apart from the end-to-end sweep tests
(``tests/test_sharepoint_subtree_sweep.py::TestRetroactiveCleanupAnonymizedScope``):
every excluded folder those exercise is ONE segment deep, and for a
single-segment path per-segment anonymization and whole-string anonymization
produce byte-identical output. A regression that anonymized ``"Dept/Secret"``
as one string — which is exactly what would stop the derived prefix from
matching what the crawl stored, i.e. reinstate #2011 — passes every one of
them. These tests pin the invariant directly; the sweep file now also carries
a nested end-to-end case.

The seam stubbed throughout is ``crawler.anonymize_markdown`` — the same one
the crawl's own ``_anonymize_identity`` goes through, so what these assert
about the derived prefix is what the crawl would have stored.
"""

from __future__ import annotations

import logging

import pytest

from connectors.sharepoint import acl_sync
from connectors.sharepoint.crawler import anonymize_path_prefix
from src.anonymization import AnonymizeResult

KEY = b"unit-test-key"


@pytest.fixture
def seam(monkeypatch):
    """Wrapping stand-in for the anonymizer that also RECORDS every text it
    was handed, so a test can assert what was fed through it, not just what
    came back."""
    from connectors.sharepoint import crawler

    seen: list = []

    def fake(text, *, key, detector=None):
        seen.append(text)
        return AnonymizeResult(f"R[{text}]", 1)

    monkeypatch.setattr(crawler, "anonymize_markdown", fake)
    return seen


class TestAnonymizePathPrefix:
    def test_each_segment_goes_through_the_anonymizer_separately(self, seam):
        """The invariant #2011's fix rests on. The crawl anonymizes a stored
        path SEGMENT BY SEGMENT (``crawler._anonymize_identity``); the cleanup
        derives its comparison prefix the same way or the two never agree for
        any folder deeper than one level."""
        assert anonymize_path_prefix("Dept/Secret/Q1", key=KEY, detector=None) == "R[Dept]/R[Secret]/R[Q1]"
        assert seam == ["Dept", "Secret", "Q1"], "the whole path must never be handed over as one string"

    def test_the_slash_structure_survives(self, seam):
        """Separators are kept, so a real folder prefix maps onto the
        anonymized prefix every file under it was stored with."""
        derived = anonymize_path_prefix("A/B", key=KEY, detector=None)
        stored = anonymize_path_prefix("A/B/C", key=KEY, detector=None)
        assert stored.startswith(derived + "/"), "component-safe prefix matching has to keep working"

    @pytest.mark.parametrize("raw", ["Dept/Secret", "/Dept/Secret", "Dept/Secret/", "Dept//Secret", "/Dept//Secret/"])
    def test_empty_segments_normalize_identically(self, seam, raw):
        """Leading, trailing and doubled ``"/"`` normalize the same on both
        sides of the comparison — a real prefix and a stored path that differ
        only in stray separators still derive to the same twin."""
        assert anonymize_path_prefix(raw, key=KEY, detector=None) == "R[Dept]/R[Secret]"

    def test_an_empty_path_derives_to_an_empty_prefix(self, seam):
        """A file at the drive root has no folder half at all — the caller
        must get ``""`` back and never a call into the anonymizer."""
        assert anonymize_path_prefix("", key=KEY, detector=None) == ""
        assert seam == []

    def test_the_cache_memoizes_each_distinct_segment_once(self, seam):
        """On the LLM detector tier every distinct segment is its own model
        call, and sibling folders share nearly all their ancestor segments."""
        cache: dict = {}
        first = anonymize_path_prefix("Dept/Alpha", key=KEY, detector=None, cache=cache)
        second = anonymize_path_prefix("Dept/Beta", key=KEY, detector=None, cache=cache)

        assert (first, second) == ("R[Dept]/R[Alpha]", "R[Dept]/R[Beta]")
        assert seam == ["Dept", "Alpha", "Beta"], "the shared ancestor must be anonymized once, not twice"
        assert cache == {"Dept": "R[Dept]", "Alpha": "R[Alpha]", "Beta": "R[Beta]"}

    def test_two_prefixes_sharing_an_ancestor_get_the_same_twin_for_it(self, monkeypatch):
        """A detector that need not repeat itself (the LLM tier) would
        otherwise give one real ancestor two different twins within a single
        derivation pass. One shared cache is what forbids that."""
        from connectors.sharepoint import crawler

        answers = iter(["R1", "R2", "R3", "R4"])
        monkeypatch.setattr(
            crawler, "anonymize_markdown", lambda text, *, key, detector=None: AnonymizeResult(next(answers), 1)
        )

        cache: dict = {}
        first = anonymize_path_prefix("Dept/Alpha", key=KEY, detector=None, cache=cache)
        second = anonymize_path_prefix("Dept/Beta", key=KEY, detector=None, cache=cache)

        assert first.split("/")[0] == second.split("/")[0]


class TestAnonymizedPrefixes:
    def test_derives_a_twin_for_every_real_prefix(self, seam):
        assert acl_sync._anonymized_prefixes(["Dept/Secret", "Legal"], key=KEY, detector=None) == [
            "R[Dept]/R[Secret]",
            "R[Legal]",
        ]
        assert seam == ["Dept", "Secret", "Legal"], "one shared segment cache across the whole list"

    def test_a_twin_identical_to_a_real_prefix_is_dropped(self, monkeypatch):
        """Nothing in the prefix was detectable, so the twin only duplicates
        a comparison the caller already makes."""
        from connectors.sharepoint import crawler

        monkeypatch.setattr(crawler, "anonymize_markdown", lambda text, *, key, detector=None: AnonymizeResult(text, 0))
        assert acl_sync._anonymized_prefixes(["Legal"], key=KEY, detector=None) == []

    def test_duplicate_twins_are_emitted_once(self, monkeypatch):
        from connectors.sharepoint import crawler

        monkeypatch.setattr(
            crawler, "anonymize_markdown", lambda text, *, key, detector=None: AnonymizeResult("SAME", 1)
        )
        assert acl_sync._anonymized_prefixes(["Legal", "Finance"], key=KEY, detector=None) == ["SAME"]

    def test_one_undecipherable_prefix_costs_only_itself(self, monkeypatch, caplog):
        """An anonymizer failure on one prefix must never take down the
        cleanup pass — every OTHER prefix still derives."""
        from connectors.sharepoint import crawler

        def fake(text, *, key, detector=None):
            if text == "Boom":
                raise RuntimeError("secret-folder-name-in-the-message")
            return AnonymizeResult(f"R[{text}]", 1)

        monkeypatch.setattr(crawler, "anonymize_markdown", fake)

        with caplog.at_level(logging.WARNING, logger=acl_sync.logger.name):
            derived = acl_sync._anonymized_prefixes(["Boom", "Legal"], key=KEY, detector=None)

        assert derived == ["R[Legal]"]
        assert "could not derive the anonymized form" in caplog.text

    def test_the_failure_warning_never_quotes_the_folder_name(self, monkeypatch, caplog):
        """The whole point of an anonymize-marked scope is that Agnes does not
        hold the real folder names. A derivation failure logs the exception
        TYPE only — an anonymizer's message could quote the very name being
        redacted."""
        from connectors.sharepoint import crawler

        def fake(text, *, key, detector=None):
            raise RuntimeError("Project Falcon Q1 acquisition")

        monkeypatch.setattr(crawler, "anonymize_markdown", fake)

        with caplog.at_level(logging.WARNING, logger=acl_sync.logger.name):
            assert acl_sync._anonymized_prefixes(["Project Falcon"], key=KEY, detector=None) == []

        assert "RuntimeError" in caplog.text
        assert "Falcon" not in caplog.text
        assert "acquisition" not in caplog.text
