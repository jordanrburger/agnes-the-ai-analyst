### Fixed
- **An MCP tool's input schema can no longer stall the server when a report
  fetch is checked.** The arguments of a report's MCP fetch were validated
  against the tool's input schema, which the upstream MCP server wrote, inside
  the API process with no time limit, so a schema with a catastrophic regex
  `pattern` could pin a CPU on every publish, run and serve check. The check
  now runs in a child process held to a CPU and memory bound, like the other
  schemas Agnes did not write. A schema that cannot be checked within that
  bound refuses the fetch with `fetch_tool_schema_unevaluable`; when the
  checker itself cannot run, the fetch is refused with
  `fetch_schema_check_unavailable` (`503` at publish, so try again). These
  checks share the evaluator's pool with the other schema checks, so many
  different schemas at once wait their turn rather than each starting a
  child, and a full pool refuses the same way.
