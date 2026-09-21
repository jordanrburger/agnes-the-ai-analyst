### Added

- Analyst sessions (`/admin/sessions`, `agnes admin sessions list`) now shows the **Outcome** of each session — succeeded, or failed with its failure type — joined from session analysis (`session_facets`), with the deciding rule, confidence and task label in the tooltip. This is a measurement from the verdict pipeline, not an error-rate threshold: "a tool call failed" and "the session went badly" stay different questions. Filter with `--outcome succeeded|failed|unknown` and `--category <task category>`; `unknown` is the third state, for conversations nobody has analysed yet, and it is never folded into either of the other two.
- The two Activity pages are now linked in both directions: a verdict chip on the sessions list opens that conversation on `/admin/session-analysis` (`?thread=<id>&source=<corpus>`, a new deep link), and the facet drawer there opens the session's transcript. `GET /api/admin/session-analysis/facets` gained a `thread_id` filter to serve it.

### Changed

- The sessions list decides whether a row is an exported web-chat conversation by the export's **signature** — the file is named after the id its own turns carry — rather than by a `chat-` filename prefix. The prefix is a naming convention and the upload API accepts any safe filename, so a laptop session pushed as `chat-quarterly-review.jsonl` was filed under Web chat and would have had its verdict looked up in the wrong corpus. This is the same test `services/session_processors/facets.py` uses to decide which driver owns a file.

### Internal

- `session_facets` is Postgres-only (A3), and the sessions browser is not a PG-only feature: on the frozen DuckDB app-state backend the listing still answers `200` with the Outcome column declared unavailable (`outcomes.available: false`), and only an explicit outcome filter refuses, with the typed `501 requires_postgres_backend`. The verdict filter is an `EXISTS` join on the facet's real key — corpus **and** thread id — inside the listing's own statement, so it inherits that statement's window and every other filter: no id list to lose the corpus on, no second guess at which timestamp to window facets by, and nothing to cap.
