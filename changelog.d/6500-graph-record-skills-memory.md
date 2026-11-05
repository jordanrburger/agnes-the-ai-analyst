### Added
- **The Record Route can add skills and organisational memory to the graph with no LLM call (`graph.record_skills_memory`, `graph_record_skills_memory`, off by default).**
  People can ask which skills and memory items mention a table or a metric, through `agnes graph edges mentions`. Each read asks
  the skill's or the item's own access rule, with no admin shortcut, so a claim from something a caller cannot read does not reach
  them. Personal memory and chats never enter; the writer refuses them on every path. Names match exactly and need no model. It needs
  `graph.record_route` and `graph.source_anchors` on too. `agnes admin graph records reconcile --kind` takes `skill` and `memory`, and
  `scripts/leak_matrix.py` takes both as a `fact_subjects[].source`.
- **A marketplace sync now runs the Record Route's sweep for skills when it finishes.**
- **`agnes admin graph records remove --kind skill|memory` (`POST /api/admin/graph/records/remove`) removes a kind's Source Records after its switch is off.**
  Turning on `graph.record_skills_memory` changes every graph read an admin makes: Library counts, type maps and facets get slower, and corrections and ingest reports narrow to what the admin can read. On a large graph those reads can pass the time limit. Turning the switch off doesn't undo this until this command has run for both kinds.

### Fixed
- **A Source Record whose name starts with punctuation, such as `[Draft] plan`, now gets a graph entity.** It was left out by a rule meant for quotes. A name that is one character or has no letter or digit is still left out.
- **The Store listing and its owner filter no longer show other people's hidden items to a paused admin or to an admin's narrowed token,** matching what the item's own page shows a paused admin. This applies whichever way `graph.record_skills_memory` is set.
