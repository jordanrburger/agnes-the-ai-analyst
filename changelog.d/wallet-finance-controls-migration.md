### Internal
- **Agent Wallet schema for the finance workspace (Postgres migration
  `0189_wallet_finance_controls`).** Chain events keep their block time and
  journal postings keep a recording time and a time basis beside the chain
  date; existing postings are marked as dated by recording. Purchases gain
  signed and sent times; wallet, allowance, mandate and merchant controls gain
  who, when and why; notices gain acknowledge and resolve fields; a per-person
  notice email setting table and paging indexes are added. No behaviour
  changes yet.
