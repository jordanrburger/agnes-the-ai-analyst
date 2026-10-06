# 04 — Which enforcement mode does a connection run in — passthrough, mirror, or service — and who chooses?

Type: grilling
Status: resolved
Blocked by: 01, 05, 14

## Question

Passthrough = every read runs under the end user's own delegated credential and the source enforces. Mirror = Agnes copies the source ACL and evaluates it. Service = today's shared identity plus Agnes RBAC only. Decide: is the mode per connection or per table/collection; can a connection mix modes; what is the default for a new connection; is `service` still allowed for sources that carry row/column rules, and if so with what warning.

## Answer

Decided with the user, 2026-09-30.

1. **The mode is set per connection** — `passthrough`, `mirror` or `service` — **with an automatic per-table exception**: in `mirror` mode, any table/object Agnes detects as carrying row or column rules (BQ row access policies / policy tags / data policies, Snowflake `POLICY_REFERENCES`, UC row filters / column masks / ABAC) is served in passthrough, because those rules cannot be mirrored faithfully (ticket 14) and the service identity would read them silently filtered.
2. **No default.** Creating a connection requires the admin to choose the mode explicitly.
3. **`mirror` is only offered where the customer trusts the connection's service identity** (ticket 05 §5); an untrusted source is `passthrough` only.
4. **`service` stays supported as a deliberate choice.** When Agnes detects row/column rules or restricted grants on a table in a `service` connection, the table still works as today, but is **permanently flagged** in admin and catalog ("protected in the source, Agnes serves it to everyone with access in Agnes") and the flag is audited. Detection runs at registration and on every rebuild.
