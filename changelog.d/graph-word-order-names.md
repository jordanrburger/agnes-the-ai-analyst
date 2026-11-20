### Added

- **Knowledge Graph names that differ only in which word they start from now resolve to one Node.** A new rollout switch, `graph_word_order_key` (off by default), adds the rule to `graph_write_time_resolution` and `graph_auto_reconcile`: "Grade-B Ripstop Polyester" joins "Ripstop Polyester Grade-B". It applies to names of three or more words, and never to a type whose ontology marks a person's name. Swapped inner words ("Rubber Cork Grade-B" against "Cork Rubber Grade-B") still don't match, and two Nodes with different values of an Identifying Attribute still go to review. Existing graphs get the new key with `scripts/facts_resolution_plan.py --write-keys --word-order`.

### Internal

- Test B's adversarial variant plants reversed person, organisation and place names and rotated product names, and `false-merges` scores the shipped resolver itself. The bench stack's sign-in domains include the Test B askers' domain again, so `load-build` can create them.
