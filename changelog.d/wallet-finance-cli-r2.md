### Added

- `agnes admin wallet trend` shows daily Agent Wallet spend by reservation or chain date with the previous period for comparison, and `agnes admin wallet top --by merchant|person|agent` ranks spend; both are in UTC days.
- `agnes admin wallet mandate show <id>` shows one Spending Mandate with its usage window, effective limits and revocation, and `agnes admin wallet agents` lists the agents that appear in wallet records.
- `agnes admin wallet notices --status open|acknowledged|resolved` filters notices by workflow state; `agnes admin wallet notice show|ack|resolve` reads a notice and records that it was acknowledged or resolved with a note.
- `agnes admin wallet notice-settings [--email all|urgent|none]` reads or sets your own Agent Wallet email preference and says which notices you receive and whether email works on the instance.
