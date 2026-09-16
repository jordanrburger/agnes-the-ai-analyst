### Internal
- **Pinned the per-segment invariant the SharePoint ACL cleanup's
  anonymize-marked path matching rests on.** Every existing test for that
  cleanup excluded a folder exactly one segment deep, for which per-segment and
  whole-string anonymization are byte-identical — a regression that derived the
  comparison prefix from the whole path at once (reinstating #2011 for any
  nested folder) passed all of them. New direct tests for
  `crawler.anonymize_path_prefix` and `acl_sync._anonymized_prefixes`
  (segment isolation, separator structure, empty-segment normalization, the
  shared segment cache, per-prefix failure isolation, and that a derivation
  failure never logs the folder name), plus nested-folder and
  key-unavailable cases end-to-end through the sweep.
