### Fixed

- **A `response_format` JSON Schema could stall the API with one request.** `POST /api/v1/agents/{slug}/responses` (and the background `agent_response` job it can degrade to) applied the schema's `pattern` / `patternProperties` regexes with Python's `re` inside the request handler, and `re` holds the GIL for a whole match, so a worker thread would not have helped: `^(a+)+$` against a near-match answer keeps the process busy for minutes to hours, and a `$ref` chain over `anyOf` does the same without any regex. The schema is now evaluated in a separate process under a 10-second bound (`src/_schema_eval_worker.py`, through `src/_subprocess_runner.py`), and the handler awaits it off the event loop. A schema that has not finished by then is a `422 schema_validation_failed` (a failed job in the background) whose `message` names the bound, with the raw answer and usage returned as for any other validation failure. Ordinary schemas and their verdicts are unchanged.
- A `$ref` in a `response_format` schema that points outside the schema (a URL) is no longer fetched. Validating the answer used to make the server issue an HTTP GET to that address, with no timeout, on the request thread. It is now reported as a schema that could not be evaluated (`422 schema_validation_failed`). References inside the schema (`#/$defs/…`, `$anchor`, `$id`) resolve as before.

### Internal

- The declared `jsonschema` floor is now 4.18 (the `referencing` registry API the evaluator builds its validator with); the locked version, 4.26, is unchanged.
