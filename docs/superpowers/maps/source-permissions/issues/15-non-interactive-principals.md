# 15 — Under whose identity do scheduled agents, data apps, shared artifacts, delegations and service callers read?

Type: grilling
Status: resolved
Blocked by: 05, 10

## Question

Owner token held offline vs viewer identity at read time vs refusal. Whether an output produced under one identity may be shown to another, and on what condition.

## Answer

Decided with the user, 2026-09-30 (with 05 and 06).

1. **Identity of a non-interactive run:** the person it acts for (owner of a scheduled agent, caller of a delegation, viewer of a data app in viewer mode) or an admin-provided service account (05 §3). Never anything else.
2. **Expired or revoked delegated token ⇒ the run fails** with a clear error and the person is notified to reconnect the source. It never falls back to a service account, even one the person may use.
3. **Data apps and live artifacts on a protected source:** `viewer` mode reads with the viewer's own token (and prompts them to connect if they have none); `shared`/owner mode reads only through a service account, and the app is then viewable only by people allowed to use that service account (06, P9). Reading under the author's identity on behalf of other people is removed for protected sources.
4. **Delivery outside Agnes** (Slack channel, e-mail, Telegram) of an output built from protected data is **the author's explicit decision**: Agnes warns that the recipients' rights are not checked and records the delivery in the audit log. This is an export by the producer, like a download — Agnes' guarantee (and the Lean `canView` model) covers reads inside Agnes, not what the author sends out.
