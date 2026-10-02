---
description: Buy a paid (x402) data source or service through the Agnes Agent Wallet
---

Buy through the Agnes Agent Wallet only when the task needs data or a
service behind a paywall and no free or already-granted source answers it.
The wallet pays from the standing Spending Mandate a person gave one Agnes
agent, so the CLI must be signed in with that agent's PAT. Read the full
guide first:

```bash
agnes wallet buy --help
```

Then check what is left on the mandate:

```bash
agnes wallet status
```

Preview before paying where the merchant offers it (a free probe or
sandbox URL), then buy with an explicit ceiling, purpose and expected
result:

```bash
agnes wallet buy <url> --max-usd <usd> --purpose "<why>" --expect "<what>"
```

The summary prints an idempotency key. If the call fails or the answer is
lost, rerun with the same `--idempotency-key` — never buy again with a
new one. A `refused: <code>` answer means nothing was paid: tell me the
code and pick another path instead of retrying.
