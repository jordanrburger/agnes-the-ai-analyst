### Fixed

- When a built-in table query is refused during statement preparation, the audit log records a SQL hash and the built-in table IDs. This also applies to dry runs.
- Catalog query refusals recorded by the query handler store a SQL hash and the refusal status. The error details are returned in the response.
