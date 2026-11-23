### Added

- **Knowledge Graph names that differ only in which word they start from now resolve to one Node.** A new rollout switch, `graph_word_order_key` (off by default), adds the rule to `graph_write_time_resolution` and `graph_auto_reconcile`: "Grade-B Ripstop Polyester" joins "Ripstop Polyester Grade-B". It applies to names of three or more words, a trailing type word may move with the rest ("Garden Store West Orchard"), and it never applies to a name with a word made only of digits or to a type whose ontology marks a person's name. Swapped inner words ("Rubber Cork Grade-B" against "Cork Rubber Grade-B") still don't match, and two Nodes with different values of an Identifying Attribute still go to review. Existing graphs get the new key with `scripts/facts_resolution_plan.py --write-keys --word-order`.

### Fixed

- **Automatic reconciliation no longer merges a Node into the wrong entity when two of the matched Nodes are related.** Nodes joined by a relationship are kept in separate merge groups, the pair goes to review, and every other matched Node joins the group it is compatible with, instead of merging into the related Node after that merge is refused.

### Internal

- Test B's adversarial variant plants reversed person, organisation and place names and rotated product names, and `false-merges` scores the shipped resolver itself. The bench stack's sign-in domains include the Test B askers' domain again, so `load-build` can create them.
