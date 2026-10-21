# Feedback and ad-hoc telemetry questions

Two audiences, two workflows:

- **Analysts**: how to report a problem or give feedback.
- **Admins**: how to ask ad-hoc telemetry questions from the terminal.

---

## For analysts: reporting a problem

There is no `agnes feedback` command in the OSS build today. To report something:

1. **Check the GitHub issues first** — your problem may already be tracked: `https://github.com/keboola/agnes-the-ai-analyst/issues`
2. **Open a new issue** if it's not there. Include:
   - Agnes CLI version (`agnes --version`)
   - What you ran, what you expected, what actually happened
   - Relevant error output (redact any secrets or PII)
3. **Message your admin** for instance-specific issues (wrong data, missing tables, access errors). Your admin can drill into your session history via `/admin/users/<id>` → Sessions.

For urgent issues blocking your work, reach out to your admin directly — they have access to server logs and can diagnose faster than a GitHub issue.

---

## For admins: `agnes admin ask`

`agnes admin ask` translates a plain-English question into SELECT SQL, runs it read-only against the `usage_*` telemetry tables, and prints the SQL it ran + results.

### Requirements

- `ANTHROPIC_API_KEY` in your environment (or server `.env`).
- Admin account on the Agnes instance.

### Usage

```bash
agnes admin ask "top 10 most-used skills last 7 days"
```

Output:
```
Question:  top 10 most-used skills last 7 days
Rationale: Counts Skill invocations per skill over the last 7 days.

SQL:
  SELECT skill_name, COUNT(*) AS invocations FROM usage_events WHERE occurred_at >= CURRENT_TIMESTAMP - INTERVAL '7 DAYS' AND skill_name IS NOT NULL GROUP BY skill_name ORDER BY invocations DESC LIMIT 10

skill_name                invocations
----------------------    -----------
sql-analyst               1243
data-explorer             892
bq-cost-estimator         441
...
```

The SQL shown is the statement the server actually ran: the server parses what the model wrote and runs its own normalised copy, so spacing, keyword case and comments can differ from the model's text.

### Example questions

```bash
# Usage patterns
agnes admin ask "which users haven't run anything in 14 days"
agnes admin ask "how many sessions ran yesterday"
agnes admin ask "top tools by error rate this month"
agnes admin ask "show daily active users over the last 30 days"

# Skill / plugin analytics
agnes admin ask "how many times was the sql-analyst skill used last week"
agnes admin ask "which skills had the highest week-over-week growth"
agnes admin ask "compare skill usage between this week and last week"

# Health
agnes admin ask "what percentage of tool calls result in errors per day"
agnes admin ask "which sessions had more than 100 tool calls in the last 7 days"
```

### What's enforced server-side

- **Usage tables only**: the server parses the generated SQL and accepts it only when every table it reads is one of `usage_events`, `usage_session_summary`, `usage_tool_daily`, `usage_marketplace_item_daily` or `usage_marketplace_item_window` (a CTE defined in the query may be read too). Any other table, a schema-qualified name (`information_schema.*`, `pg_catalog.*`, `public.*`) or a file path in table position is rejected, wherever it appears: a subquery, a `UNION` branch, or behind a CTE that reuses its name.
- **Functions from an allowlist**: aggregates, window functions, and date, string, math and array functions only. Anything that can read data by name, run SQL text, read files, reach the network, change session state or write (`query_to_xml`, `table_to_xml`, `lo_*`, `pg_read_*`, `dblink`, `current_setting`, `set_config`, DuckDB's `read_*` and `query_table`) is rejected, as is a cast to an object-identifier type such as `regclass`.
- **SELECT-only**: a single `SELECT` (or `WITH … SELECT`, but not `WITH RECURSIVE`); `INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`, `TRUNCATE`, `SELECT … INTO` and row locks (`FOR UPDATE` / `FOR SHARE`) are rejected. This is enforced even if the LLM produces a mutating query.
- **Read-only, bounded execution**: on Postgres the statement runs in a `READ ONLY` transaction; on the DuckDB app-state backend it runs in a transaction that is always rolled back. Either way it is cancelled after 30 seconds (`SQL execution timed out after 30 s`), and the server fetches at most 1,001 rows and returns the first 1,000 with `truncated: true` when there were more.
- **Audit log**: every `admin ask` request writes one `usage.ask` row to `audit_log`, visible at `/admin/activity`. The row holds metadata, never content: the question's length (`question_chars`), a SHA-256 of the SQL (`sql_hash`), the usage tables it read (`tables`), the row count and whether it was truncated, and the LLM and execution times. A rejected query records the rejection reason; a failed one records the error class and whether it timed out. The question and the SQL text are returned to you in the response but are not stored.
- **Model**: Claude Haiku (fast, cheap). The SQL is shown before results so you can verify it before acting on the numbers.

### Limitations

- The LLM maps questions to the `usage_events` schema. Highly specific or schema-crossing questions may produce incorrect SQL — always review the generated query.
- A question whose SQL runs longer than 30 seconds fails; ask for a shorter date range or use the daily rollup tables.
- Does not have access to `sync_state`, `audit_log`, or other system tables — only the five `usage_*` tables listed above.
- A function outside the allowlist rejects the query even when it is harmless; rephrase the question and the model usually picks an allowed one.
