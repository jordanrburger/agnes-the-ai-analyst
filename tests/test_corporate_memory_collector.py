"""Tests for the corporate-memory dedup helper."""


class TestFindDuplicateInCategory:
    """Unit tests for the pure matching helper."""

    @staticmethod
    def _existing(content: str, *, category: str = "performance", status: str = "approved") -> dict:
        return {
            "km_existing": {
                "id": "km_existing",
                "title": "Existing tip",
                "content": content,
                "category": category,
                "tags": [],
                "source_users": ["alice"],
                "status": status,
            }
        }

    def test_exact_match_after_normalization_is_duplicate(self):
        """Casefold + collapsed whitespace + edge punctuation differences
        don't matter — the underlying fact is identical."""
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequent query columns.")
        candidate = "  always add INDEXES for frequent   query columns  "
        assert _find_duplicate_in_category(candidate, "performance", existing) == "km_existing"

    def test_near_duplicate_above_threshold_is_duplicate(self):
        """A reworded restatement of the same fact (ratio >= 0.9) is caught
        even though it is not byte-identical."""
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequently queried columns to speed up reads.")
        candidate = "Always add an index for frequently queried columns to speed up reads."
        assert _find_duplicate_in_category(candidate, "performance", existing) == "km_existing"

    def test_distinct_item_is_not_a_duplicate(self):
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequent query columns.")
        candidate = "Rotate the staging API key every 90 days."
        assert _find_duplicate_in_category(candidate, "performance", existing) is None

    def test_sub_threshold_similarity_is_not_a_duplicate(self):
        """Related, same-topic, but a materially different claim must pass
        through. When in doubt, don't skip — a false 'duplicate' silently
        drops a real finding, which is worse than a duplicate landing in the
        human triage queue."""
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequent query columns to speed up dashboard reads.")
        candidate = "Consider adding indexes on columns that show up in WHERE clauses to speed up dashboard reads."
        assert _find_duplicate_in_category(candidate, "performance", existing) is None

    def test_different_category_is_not_compared(self):
        """The comparison set is same-category only — cheap, and avoids
        cross-domain false positives on generic wording."""
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequent query columns.", category="performance")
        candidate = "Always add indexes for frequent query columns."
        assert _find_duplicate_in_category(candidate, "debugging", existing) is None

    def test_pending_suggestion_also_counts_as_existing(self):
        """A duplicate of an item still awaiting review (status='pending')
        must be caught too, not only duplicates of already-approved items."""
        from services.corporate_memory.collector import _find_duplicate_in_category

        existing = self._existing("Always add indexes for frequent query columns.", status="pending")
        candidate = "always add indexes for frequent query columns"
        assert _find_duplicate_in_category(candidate, "performance", existing) == "km_existing"
