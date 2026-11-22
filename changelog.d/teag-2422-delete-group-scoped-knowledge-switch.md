### Removed
- **The switch for groups that keep their own knowledge is gone.** Groups listed
  under `corporate_memory_v2.knowledge_groups` now always keep their own
  knowledge. `features.memory_group_scoped_knowledge` has been on by default
  since 2026-11-18, and an instance on that default sees no change. An instance
  that had turned it off now works like the default: listed groups decide who
  receives new knowledge and who is offered its open questions, and a memory
  check runs for knowledge shared with one group while that group exists. A
  value left in an instance's settings is ignored and hidden from `agnes admin
  config export`; `agnes admin config apply` skips it with a note, and a save
  that sets it is refused. Send `null` to remove a leftover value.
