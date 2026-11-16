### Removed
- **A table's access rule no longer takes a required linked identity.** The
  `access_policy_required_identity` field, `agnes admin update-table
  --require-identity` and the `policy_requires_linked_identity` error are gone,
  and a migration drops the stored column. Setting it needed the
  `synced_row_rules` switch, which now covers only rules with a time limit.
