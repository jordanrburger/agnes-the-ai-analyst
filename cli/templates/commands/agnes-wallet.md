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

When the budget is the agent owner's shared one, `status` names whose budget pays
and shows no balance; `agnes wallet funding --agent <agent-id>` says the same.

If you do not know which service to buy from, search the x402 catalog for
services the wallet can pay, cheapest first. A listing is not an
endorsement:

```bash
agnes wallet discover "<words>" --max-usd <usd>
```

Quote first: the same command with `--quote` asks the merchant for its
price and terms and pays nothing. If the merchant documents a free preview
of the answer, use it. Any call without `--quote` can pay.

```bash
agnes wallet buy <url> --max-usd <usd> --purpose "<why>" --expect "<what>" --quote
```

Read the mandate's task with `agnes wallet status` first. `--purpose` is an honest explanation of how this purchase contributes to that task, not a copy of its wording. Then buy with the same explicit ceiling, purpose and expected result:

```bash
agnes wallet buy <url> --max-usd <usd> --purpose "<why>" --expect "<what>"
```

The summary prints an idempotency key. If the call fails or the answer is
lost, rerun with the same `--idempotency-key` — never buy again with a
new one. A `refused: <code>` answer means nothing was paid: tell me the
code and pick another path instead of retrying.

`agnes wallet status` shows the payment window for new payments: how long
a merchant can collect what the wallet signs. A `202` (or any `2xx`) is the
delivered answer; when it gives a status URL, fetch the result from that
URL instead of buying again.
