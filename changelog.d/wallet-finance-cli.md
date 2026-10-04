### Added
- **Finance commands in `agnes admin wallet`.** `purchase <id>` shows one
  Wallet Purchase with its timeline, settlement and delivery outcome;
  `reconciliation [--since --until]` shows period cash by chain date, the
  bridge from reservation date and the current reconciliation;
  `ledger [--since --until --kind]` lists ledger entries; `exposure --scope
  --id` shows what is still in flight for a wallet, person, mandate or
  merchant; `mandates [--status --user --agent]` lists every Spending Mandate
  with its usage and effective limits; `mandate revoke <id> --reason` revokes
  any user's mandate; `funding-users <q>` and `people <q>` find people by name
  or email. Every read takes `--json`; lists take `--limit` and `--cursor`,
  and `--all` follows the cursor to the last page.

### Changed
- **BREAKING** `agnes admin wallet freeze` requires `--reason`, and
  `allowance set --frozen` takes `--reason` (required by the server to freeze
  a person). `unfreeze`, `resume-scan` and the merchant commands accept an
  optional `--reason` that is kept in the audit.
- **BREAKING** `agnes admin wallet` follows the new finance API shapes: the
  overview shows the ledger balance, available, pending and signed amounts
  from one snapshot, the chain balance with its observation time, the
  reconciliation state and what needs attention; a figure that cannot be
  computed prints as unknown with its reason, never as zero. People and agents
  print by name with deleted ones kept by id. Every control prints the record
  before and after and the remaining exposure before and after the action.
- `agnes admin wallet purchases` takes a repeatable `--state`, `--sort`,
  `--order`, `--cursor` and `--all`; `--csv` streams the uncapped export to
  stdout and prints the applied filters and its as-of time to stderr.
