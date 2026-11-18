### Changed
- **Health & impact can compare only conversations people started.** With the new
  `memory_impact_interactive_only` switch on (Corporate memory → Compare only conversations people started,
  off by default), the comparison of conversations a memory item reached with those it didn't leaves out
  scheduled, delegated and API runs and notification feeds. Those runs get different items, or none, and
  succeed at different rates for reasons unrelated to memory, so they could flag a Topic where no item was
  at fault. Conversation Taxonomy node impact follows the same switch.
