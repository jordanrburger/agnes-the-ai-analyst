# Refusals and what to do

A refusal in `error` (CLI: `refused: <code>`) names its reason and nothing
was paid by that call. A `refusal` inside a purchase outcome is different: the
purchase may already be signed or paid, and only further delivery attempts
were stopped; read `state`, `paid` and `delivered`. Every send is checked first,
the first one included, so a signed purchase can come back unsent with
`no_active_mandate`, `merchant_blocked`, `run_cancelled` or a frozen-wallet code
in `refusal`. It stays signed and outstanding until the chain settles it or
confirms it unused after its payment window; do not buy it again meanwhile. Do not repeat the same
call; fix the cause, pick another path or ask the person. Who fixes a wallet, allowance or merchant state is in
`finance.md`.

## Purchase refusals

| Code | Meaning | What to do |
|---|---|---|
| `wallet_disabled`, `wallet_not_configured` | Wallet switched off, or no key or chain endpoint yet | Tell the user; an admin must act |
| `wallet_frozen` | Finance froze all spending | Tell the user; a finance manager unfreezes |
| `wallet_halted` | Reconciliation found the chain no longer matches what was recorded and stopped | Tell the user; a finance manager checks the chain and resumes |
| `chain_unavailable` | The wallet's own chain endpoint points at another network (a 402 refusal) or could not be reached (a 503, see below). Either way it is an Agnes-side failure and the purchase was released before payment | Retry later; a same-key retry answers `purchase_released (chain_unavailable)`, and only then use a new idempotency key. If it lasts, an admin fixes the endpoint |
| `wallet_requires_agent` | The call is not from an agent working for this person: a person's own login, a shared chat joined as a participant, a session working for someone else, a deleted agent or a deactivated owner | Buy from an agent chat the person owns, or with a desktop agent token |
| `wallet_system_agent` | A system agent cannot spend | Use a person's own agent |
| `no_active_mandate` | No active, unexpired mandate for this agent and person (also after a wallet key change) | Ask the person to create one (`mandates.md`) in the agent's Spending section, or to ask the agent owner to share theirs. The text is the same whether or not the owner has a budget, so never tell the person the owner has one |
| `mandate_exhausted` | This purchase would exceed what remains, counting purchases still outstanding | Try a smaller purchase or wait for outstanding ones to resolve; otherwise ask the person to raise the amount with an edit (a second standing mandate is refused); a monthly one refills next month |
| `allowance_missing`, `allowance_daily_exhausted`, `allowance_monthly_exhausted`, `user_frozen` | The person's allowance does not allow it (daily and monthly windows are UTC) | Wait for the window to reset or ask finance |
| `merchant_blocked`, `merchant_budget_exhausted` | Finance blocked the merchant or its ceiling is reached | Pick another merchant or ask finance |
| `over_max_amount` | The price is above your `max_amount_usd` | Re-quote; raise `max_amount_usd` only if the answer is worth it |
| `over_purchase_cap` | The price is above the mandate's per-purchase cap or the merchant's own published maximum, whichever is lower. A quote reports it before you buy | Find which one binds: the person can raise the mandate cap, but not the merchant's maximum; then choose a cheaper request or another service |
| `over_instance_ceiling` | The price is above the instance's per-purchase ceiling | Choose a cheaper service; an admin owns the ceiling |
| `unsupported_terms`, `payee_mismatch` | The merchant asked for something the wallet does not do (only the exact scheme, USDC, on the wallet's network), or the payee changed. The detail names the wallet's network and what the merchant offered | Do not retry; choose another service, ideally one on the wallet's network (`wallet_status` names it) |
| `purchase_in_flight` | Another purchase on this mandate is being reserved, or this key's own purchase is still reserved | Wait a moment, then retry with the same idempotency key; do not start another purchase meanwhile |
| `duplicate_intent` | The same request is still signed and unresolved, or ran in the last 10 minutes, under another idempotency key | Use that earlier call's result (retry with its key) instead of buying again; a person can check `agnes wallet purchases`. A deliberately different request (for example with a client reference) goes through at once |
| `purchase_released` | This key's purchase was released before payment | Retry with a new idempotency key |
| `idempotency_conflict` | The key was reused with a different request | Use a new key for a new request |
| `request_too_large` | The request body is over 1 MB | Send less |
| `intent_rejected` | The purchase check (when the instance has it on) found the purchase does not fit the mandate's task. The detail gives the check's reason and quotes the task it was judged against | Show the person the reason and the quoted task; ask them to edit the task if it is too vague, or buy something it covers |
| `intent_check_unavailable` | The purchase check could not run, so it fails closed | Retry later |
| `mandate_task_not_actionable` | The mandate's task authorizes nothing (a label or a question) | Ask the person to rewrite the task |
| `purchase_in_flight` (shared budget) | Another person's purchase on the shared budget is being reserved; the budget takes one reservation at a time | Wait a moment and retry with the same idempotency key |
| `mandate_changed` | The mandate was edited while this purchase was being checked | Nothing was paid; read `wallet_status` again and repeat the purchase |
| `run_cancelled` | The run you are working in was stopped (its session was deleted, or someone cancelled it) | Nothing was paid; stop buying and finish without the purchase |
| `authorization_ceiling_invalid` | The instance's payment window setting is invalid, so nothing is signed; the purchase was released before payment | Tell the user; an admin fixes `wallet.authorization_validity_seconds`. A same-key retry answers `purchase_released (authorization_ceiling_invalid)`, and only then use a new idempotency key |
| `discovery_unavailable` | The service catalog is not synced yet | Use a URL you already know, or try later |
| `use_buy_access` | The URL is sold as prepaid access | Use `wallet_buy_access` (`access.md`) |

## Other errors from the purchase path

| Code | Meaning | What to do |
|---|---|---|
| `invalid_request` | The URL or arguments are malformed | Fix the call |
| `merchant_unreachable` | The merchant did not answer | Retry later or choose another service |
| `chain_unavailable` | The wallet's own chain endpoint could not be reached (503); the purchase was released before payment | Retry later; a same-key retry answers `purchase_released (chain_unavailable)`, and only then use a new idempotency key |
| `signing_unavailable` | The wallet's signing key does not match its operating address (503); the purchase was released before payment | Tell the user; an admin checks the wallet key. A same-key retry answers `purchase_released (signing_unavailable)` |
| `purchase_failed` | The server could not complete the purchase | Retry with the same idempotency key; the stored outcome comes back if one exists |
| `wallet_unavailable`, `wallet_tool_failed`, `wallet_request_failed`, `bad_response` | The tool could not reach the Agnes server or read its answer | Retry with the same idempotency key; if it lasts, tell the user |

## Credential and caller codes

| Code | Meaning | What to do |
|---|---|---|
| `stack_surface_credential`, `credential_surface_not_allowed` | The `agnes auth login` token cannot change spending | The person imports a full-surface token (`mandates.md`) |
| `agent_pat_not_allowed` | An agent token cannot do this (mandates, allowances, controls) | The person does it |
| `sandbox_credential_not_allowed`, `restricted_principal_not_allowed`, `service_token_not_allowed`, `storage_token_not_allowed` | This credential cannot do a person's action | The person does it with their own login |
| `caller_unresolved`, `connection_not_in_scope` | Purchased-access call from an unknown caller or outside the agent's scope | See `access.md` |
| `agent_not_selected_mode` | Agent tokens exist only for agents with their own scope | The owner narrows the agent's scope (`desktop.md`) |
| `wallet_grant_required` | Finance data needs an Agent Wallet grant | Not for answering a user's own question |

## Purchase history

`wallet_history_agent_token` or a 401 on an agent token (agent tokens cannot
read history), `wallet_history_agent_scope` (an agent run asked for another
agent's purchases), `wallet_history_not_available` (a connector not bound to one
of the person's conversations). The person runs `agnes wallet purchases` with
their own login.

## Mandate and access codes

Mandate create and edit codes are in `mandates.md`; purchased-access codes
(`access_*`, `sharing_*`, `not_access_manager`, `renewal_in_flight`, tool-call
errors) are in `access.md`.
