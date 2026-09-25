### Fixed

- A structured answer (`response_format`) no longer fails validation because the agent wrote a sentence before its first tool call. The answer of a tool-using turn is all the text the turn produced, so a run whose JSON was correct was rejected as `schema_validation_failed` for an opening line like "I'll start by checking..." — which lost the paid-for answer of a scheduled run and, with it, the outcome the schedule's next run was meant to read. Validation still tries the whole answer first, then takes the JSON value that ends it (one that opens a line and runs to the end, optionally closed by the fence it sat in), then the last fenced block that parses. Text after a bare value, a value that starts in the middle of a sentence, `NaN` / `Infinity`, and anything nested past 100 levels are refused as before, and the scan looks at a bounded number of brace-led lines.

### Changed

- A scheduled run's structured-output directive no longer asks for the JSON alone: it asks the agent to write its answer as it normally would and to end it with the JSON in a ```json block. The conversation a person reads afterwards is then the answer, not markdown escaped inside a JSON string; the JSON is still what is validated and stored as the run's `outcome`. The direct `POST /api/v1/agents/{slug}/responses` call keeps the JSON-only directive.
