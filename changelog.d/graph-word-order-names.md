### Changed

- **Knowledge Graph names that differ only in which word they start from now resolve to one Node.** With `graph_write_time_resolution` or `graph_auto_reconcile` on, "Grade-B Ripstop Polyester" joins "Ripstop Polyester Grade-B". It applies to names of three or more words, and never to a type whose ontology marks a person's name. Swapped inner words ("Rubber Cork Grade-B" against "Cork Rubber Grade-B") still don't match, and two Nodes with different values of an Identifying Attribute still go to review. Existing graphs get the new key with `scripts/facts_resolution_plan.py --write-keys`.

### Internal

- Test B's adversarial variant plants reversed person, organisation and place names and rotated product names, and `false-merges` scores the shipped resolver itself. The bench stack's sign-in domains include the Test B askers' domain again, so `load-build` can create them.
