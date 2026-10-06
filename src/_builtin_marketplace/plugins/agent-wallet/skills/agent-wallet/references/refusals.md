# Refusals and what to do

A refusal names its reason and nothing was paid. Do not repeat the same call;
fix the cause, pick another path or ask the person. In tool results the code is
in `error` (`refusal` inside a purchase outcome).

| Code | Meaning | What to do |
|---|---|---|
| `wallet_disabled`, `wallet_not_configured`, `wallet_frozen`, `wallet_halted` | Wallet off, not set up, frozen, or stopped on a chain mismatch | Tell the user; finance or an admin must act |
| `chain_unavailable` | The chain could not be reached; the hold was released | Retry later |
| `wallet_requires_agent`, `caller_unresolved` | The call is not from an agent working for this person | Ask in an agent chat they own |
| `no_active_mandate` | No budget for this agent | Ask the person to create one (web builder or their own CLI token) |
| `mandate_exhausted` | The budget is used up | Ask the person to create a new one or edit it |
| `allowance_missing`, `allowance_daily_exhausted`, `allowance_monthly_exhausted`, `user_frozen` | The person's allowance does not allow it | Ask finance |
| `merchant_blocked`, `merchant_budget_exhausted` | Finance blocked the merchant or its ceiling is reached | Pick another merchant or ask finance |
| `over_max_amount`, `over_purchase_cap`, `over_instance_ceiling` | The price is above your `max_amount_usd`, the mandate cap, the merchant's published maximum or the instance ceiling | Re-quote; raise `max_amount_usd` only if the answer is worth it; a cap change is the person's |
| `unsupported_terms`, `payee_mismatch` | The merchant asked for something the wallet does not do, or the payee changed | Do not retry; choose another service |
| `purchase_in_flight`, `duplicate_intent` | Another purchase is being reserved, or the same request just ran | Wait, then check `wallet_my_purchases` before retrying |
| `purchase_released` | This key's purchase was released before payment | Retry with a new idempotency key |
| `intent_rejected` | The purchase check found the purchase does not fit the mandate's task | Say what the task covers; ask the person to edit the task (`agnes wallet mandate update`) or buy something it covers |
| `intent_check_unavailable` | The purchase check could not run, so it fails closed | Retry later |
| `mandate_task_not_actionable` | The mandate's task authorizes nothing (a label or a question) | Ask the person to rewrite the task (web builder, or `agnes wallet mandate update <id> --task ...`) |
| `mandate_changed` | The mandate was edited while this purchase was being checked | Nothing was paid; read `wallet_status` again and repeat the purchase |
| `request_too_large`, `idempotency_conflict` | Over the size limit, or the key was reused with a different request | Shrink the request or use a new key |
| `discovery_unavailable` | The service catalog is not synced yet | Use a URL you already know, or try later |
| `use_buy_access` | The URL is sold as prepaid access | Use `wallet_buy_access` |
| access codes (`access_*`, `sharing_*`, `not_access_manager`, ...) | Purchased Access problems | See the Purchased Access page of the documentation |

HTTP errors from the history route: `wallet_history_agent_token` or a 401 on
an agent token (agent tokens cannot read purchase history), `wallet_history_agent_scope`
(a restricted agent run asked for another agent's purchases).
