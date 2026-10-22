### Fixed

- **A query with a column alias that is a DuckDB keyword now gets a refusal that says how to fix it.** DuckDB refuses an alias without `AS` when the name is one of its keywords, for example `CAST(x AS DATE) day` or `any_value(o) owner`. The `sql_not_parseable` message said only `syntax error at or near "day"`. It now names each such alias and says to write `AS` before it or put it in double quotes. The hint is added only when the statement parses after `AS` is added. The workspace prompt also tells the agent to write `AS` before every column alias.
