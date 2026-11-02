### Fixed
- `agnes explore` and `agnes metrics` lookups now percent-encode the table or metric name in the request path, so a name containing `/`, `?`, `#` or a control character is looked up as named and reports "not found" instead of crashing or requesting a different path.
