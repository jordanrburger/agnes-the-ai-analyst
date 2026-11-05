### Fixed
- **Agents are no longer told to get totals from the Knowledge Graph's row-capped tools.**
  `graph_search` and `graph_edges` stop at 100 rows and can't count or sum, yet their
  descriptions recommended them for aggregation and said `graph_edges` lists every
  Relationship of a type. The tool descriptions, the default Workspace Prompt, the
  instructions a persona agent gets and `agnes graph` help now say what the tools return,
  how to recognise a cut result, and that a cut result isn't a total. An agent uses
  `graph_type_map` for the exact count per type and calculates only over a result that wasn't
  cut. Otherwise it gives a count as "at least N" and says a sum or average can't be worked
  out. Tool behaviour is unchanged. An instance with its
  own Workspace Prompt keeps that text until an admin edits it.
