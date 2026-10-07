# 17 — What happens when the source is unreachable, a token expired, or a mirrored ACL is stale?

Type: grilling
Status: resolved
Blocked by: 04, 05

## Question

Generalise SharePoint's `must_not` / `should_not` switch: deny vs last-known-good with disclosure, maximum staleness per mode, and the user-facing message.

## Answer

Decided with the user, 2026-09-30.

1. **Passthrough:** a source that is unreachable or a delegated token that is missing/expired means the read fails — there is nothing to fall back to (15 §2: never the service account).
2. **Mirror staleness: generalised `must_not`.** Until a configurable limit (default proposal 24 h) after the last successful ACL sync, Agnes decides on the last known mirror and tells the user it may be stale; past the limit it serves nothing from that source until a sync succeeds. Replaces today's SharePoint-only `acl_max_stale_hours` (72) / `should_not` switch for protected sources.
3. **Every refusal says why and what to do**, as a structured reason for both the user and the agent: token expired → reconnect source X; column/table protected in the source → rewrite without it (agent retries with `EXCEPT`); source unavailable; mirror past its staleness limit. It never reveals withheld content — it does name what is missing (decided: explicit reasons over hiding the existence of protected objects).
