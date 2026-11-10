# ADR 0018: Table access rules may depend on time

Status: accepted (2026-11-09, product owner decision Q46 of TEAG-1344 "Power BI row rules in Agnes"; behind the `synced_row_rules` rollout switch)

A table access rule (an access policy, [`docs/table-access-policies.md`](../table-access-policies.md)) was designed so that its answer depended only on the caller's identity and the table's data. Two reads with the same identity over the same data gave the same rows, which is what made every cache keyed on "rule text + identity + data version" correct.

The Power BI sync (TEAG-1344) writes the rules of the tables it manages and must stop granting rows when it stops running: decision Q46 says the last rule holds at most N hours (default 48) after the last successful read of Power BI, then the table returns 0 rows for everyone except Agnes admins and the configured full-access group. Q46 also says this bound is part of the rule SQL, not a separate Agnes capability. So a rule may now say:

```sql
SELECT * FROM t
WHERE list_contains($user_groups, '<full-access group>')
   OR (CURRENT_TIMESTAMP < TIMESTAMPTZ '2026-11-12 18:00:00+00:00' AND ...)
```

The answer of such a rule changes when the clock passes the instant, with no change to the rule, the identity or the data.

## Decision

1. **One shape only.** With `synced_row_rules` on, the rule validator accepts `CURRENT_TIMESTAMP` only as one side of `<`, `<=`, `>` or `>=` whose other side is `TIMESTAMPTZ '<ISO instant with an explicit offset>'` (`policy_time_comparison` refuses anything else). `now()`, `CURRENT_DATE` and the other clock functions stay refused.
2. **A zoned instant, so every engine agrees.** A literal without an offset is read in the session time zone, and that zone differs between engines and between sessions of one engine. With an explicit offset the literal is an instant: DuckDB (local, materialized, Keboola, and Snowflake remote tables, which are DuckDB views over the attached catalog) compares `TIMESTAMPTZ` values as instants in any session zone; the BigQuery and Databricks transpiles become `CAST('...+00:00' AS TIMESTAMP)`, and `TIMESTAMP` is an instant on both. The transpile check runs for BigQuery, Databricks and Snowflake at save time, as for every remote rule.
3. **Caches and stored results respect the bound.** A result computed before a bound must not be served after it:
   - the data-app query cache does not store a result over a table whose rule has a bound still in the future, and its key now carries the rule text of every table it reads, so an edited rule is never answered from an older entry;
   - the v2 sample cache does not store such a sample, and its key is now built from the very rule text and identity values that produced the rows (this also closes a race where group membership was read twice);
   - artifact live-data results (viewer mode, filtered and parameter runs, and shared mode) are withheld when a bound of the table's current rule lies between the moment the rows were computed and now. A refresh computes them again under the rule as it is.
4. **Agnes keeps no expiry of its own.** It does not know which rules come from Power BI or what N is; it only evaluates the SQL and checks the instants written in it.

## Considered options

- **An expiry column on the rule, enforced by Agnes.** Declined by Q46: the bound belongs to the rule SQL, and a second mechanism would need its own UI, API, audit and remote-engine handling.
- **Allow `CURRENT_TIMESTAMP` anywhere.** Declined: `CURRENT_TIMESTAMP < TIMESTAMP '...'` (no zone) evaluates differently on DuckDB in a non-UTC session, and a free-form time expression cannot be checked by the caches.
- **Bypass every cache for every policied table.** Declined: rules without a time bound keep their caching; only rules whose bound is still ahead lose it.

## Consequences

- A rule renewed by the sync gets a new bound on every run, so the data-app and v2 sample caches never cache tables with synced rules. That is the price of the bound; the reads still run, filtered.
- A shared artifact over a table whose rule bound has passed shows no rows with a message until it is refreshed, even when its data identity is an admin.
- **Out of scope, documented (Q29):** a snapshot already downloaded with `agnes pull` or `agnes snapshot create` keeps its rows after the bound until it expires or is refreshed; rows a person copied elsewhere (a chat answer, a downloaded file) are not taken back.
- An admin authoring a rule by hand can use the same shape, so the bound is not specific to Power BI.
