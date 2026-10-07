# Finance and admin: who does what

Every setting and control is a person's decision. No agent credential can set
a key, an allowance, a limit, a freeze or a revocation, whoever owns it. An
agent may read, explain and propose; a person acts on the Wallet page
(`/wallet`) or with `agnes admin wallet ...`.

## Roles

| Role | Granted by | Can |
|---|---|---|
| Instance admin | Admin group | wallet key and chain endpoint (`agnes admin wallet key generate|set|delete`, `rpc set [--network]`, `secrets`), switches and `wallet.*` settings in server configuration, plus everything a manager can |
| Finance manager | Agent Wallet grant `default` | all reads and exports; allowances (set, freeze, unfreeze), merchants (block, promote with ceilings, unblock), wallet freeze, unfreeze and `resume-scan`, revoking anyone's mandate, revoking, narrowing, locking, reprovisioning and testing purchased access; acknowledging and resolving notices |
| Finance investigator | grant `finance-investigate` | all reads and exports; acknowledging and resolving notices; no spending control |
| Finance reader | grant `finance-read` | all reads and exports; no controls, no acknowledging |

Notices addressed to wallet grant holders go to all three finance roles and
admins, in the app and, when the instance has mail set up and the person's
settings allow, by email. Some notices (allowance at 80 or 100 %, access
expiring) go to the funding person instead or as well. Controls also need a person's own credential: a chat sandbox, an agent
token or a restricted agent run is refused.

## A finance agent

An agent working for a finance member, in a chat or agent session, reads with
its owner's grant: `wallet_overview`, `wallet_purchases`, `wallet_purchase`,
`wallet_reconciliation`, `wallet_ledger`, `wallet_exposure`,
`wallet_mandates`, `wallet_mandate`, `wallet_funding_users`,
`wallet_spend_trend`, `wallet_top_spend`, `wallet_agents`, `wallet_notice`,
`wallet_access_overview`. A desktop agent token cannot read them. Anyone
without a grant gets `wallet_grant_required` (403).

Use them to explain the Wallet page, a notice, a person's or agent's spend, or
to propose an action; then name the control and who may run it. Never run a
control and never present a proposal as done.

## Which person fixes which state

| State the user hits | Who acts | How |
|---|---|---|
| `wallet_not_configured`, `wallet_not_provisioned` | admin | First run `agnes admin wallet secrets` and read the error detail. A missing chain endpoint needs only `rpc set`. Run `key generate` only for the first setup or a deliberate rotation: a new key replaces the operating wallet and expires every active mandate |
| `wallet_frozen` | finance manager | `agnes admin wallet unfreeze` |
| `wallet_halted` | finance manager | check the wallet on a block explorer, then `agnes admin wallet resume-scan --reason ...` |
| `chain_unavailable` lasting | admin | the chain endpoint points at the wrong network or is down; fix it with `rpc set` |
| `allowance_missing`, `allowance_*_exhausted`, `user_frozen`, `allowance_frozen` | finance manager | `agnes admin wallet allowance set <email> --daily ... --monthly ...` or `allowance unfreeze` |
| `merchant_blocked`, `merchant_budget_exhausted` | finance manager | `merchant unblock`, or a higher ceiling with `merchant promote` |
| `over_instance_ceiling` | admin | `wallet.max_purchase_usd` in server configuration |
| `intent_check_unavailable` lasting | admin | the intent check's model provider |
| `access_revoked`, `sharing_locked` | finance manager | a deliberate decision; revocation is final |

## Notices

Kinds that need action: a purchase that stays signed (`purchase.unresolved`), a
low wallet balance, a halted reconciliation, a chain endpoint on the wrong
network, an outflow no purchase explains, a canceled purchase, a failed access
delivery or provisioning, a low access balance. Activity kinds: a new merchant,
an allowance at 80 % or 100 %, a deposit, an access expiring or expired.

Live conditions (halted or stale reconciliation, unexplained outflow, overdue
settlement, low balance) stay listed while they last and cannot be dismissed.
A notice is acknowledged, then resolved with a note (`note_required`). Each
person sets email delivery (all, urgent, none) and mutes only the Recent
activity kinds listed in `mutable_kinds` (a Needs action kind cannot be muted,
even a warning) with `agnes admin wallet notice-settings`.

## Setup, key change or leak

- Choose `wallet.network` before the first key: `base-sepolia` (test) is the
  default, `base` is mainnet, and purchased access (Apify) needs `base`. Set the
  chain endpoint for that network and fund the address with that network's
  USDC. Changing the setting later does not move the existing wallet: the
  next `key generate` or `key set` creates a wallet on the new network, and
  that is refused while the current wallet on the old network still has
  reserved or signed purchases (`purchases_in_flight`).
- `key generate` shows the key once: keep a secure backup.
- Replacing or retiring the key (`key set`, `key delete`) expires every active
  mandate on the old wallet; people must create them again. A freeze carries
  over to the new wallet.
- `key delete` only removes the key Agnes stores. It moves no funds and does not
  cancel payments already signed. Allowances and freezes do not protect against
  someone who holds the key: on a leak, move the funds out with the key through
  a secure signing path, `key delete`, then generate a new key.

## Finance and admin codes

| Code | What to do |
|---|---|
| `wallet_grant_required` | No Agent Wallet grant |
| `reason_required`, `reason_too_long`, `note_required`, `note_too_long`, `amounts_required` | Give a reason or note of allowed length, or the merchant ceilings a promotion needs |
| `allowance_changed` | Reload and retry |
| `control_audit_failed` | The control was not applied; retry |
| `user_not_found`, `allowance_not_found`, `merchant_not_found`, `purchase_not_found`, `notice_not_found`, `wallet_not_found`, `exposure_scope_not_found` | Re-list and correct the id; a missing exposure scope is not zero exposure |
| `id_required` | Give the id of the chosen exposure scope |
| `notice_already_acknowledged`, `notice_already_resolved` | Reload; do not repeat a finished action |
| `wallet_not_active`, `scan_not_halted` | Reload the wallet state and use the control that fits it |
| `invalid_query`, `invalid_cursor`, `invalid_status`, `period_too_long` | Fix the filters; restart paging with the same filters; use a listed status; shorten the period |
| `export_busy` | Retry shortly |
| `invalid_email_mode`, `invalid_muted_kinds`, `notice_kind_not_mutable` | Use `all`, `urgent` or `none`, and only kinds from `mutable_kinds` |
| `invalid_wallet_setting` | An admin corrects the named setting |
| `vault_key_not_configured` | An operator sets the server's vault key |
| `invalid_private_key`, `rpc_url_must_be_https`, `unsupported_wallet_network` | Correct the key (through the hidden prompt), use an https endpoint, or choose a supported network |
| `purchases_in_flight` | A key that would create a wallet on another network waits until the current wallet's reserved or signed purchases settle or are released |
