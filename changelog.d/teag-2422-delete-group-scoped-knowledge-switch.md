### Removed
- **The switch for groups that keep their own knowledge is gone.** Groups listed
  under `corporate_memory_v2.knowledge_groups` now always keep their own
  knowledge; with no groups listed, nothing changes. `features.memory_group_scoped_knowledge`
  has been on by default since 2026-11-18 and has no off position now. A value
  left in an instance's settings is ignored and hidden from `agnes admin config
  export`; `agnes admin config apply` skips it with a note, and a save that sets
  it is refused. Send `null` to remove a leftover value.
