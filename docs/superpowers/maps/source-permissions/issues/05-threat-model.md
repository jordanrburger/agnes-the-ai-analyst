# 05 — From whom must restricted data be kept — other users, agents, admins, the Agnes operator, the connection's own service identity?

Type: grilling
Status: resolved
Blocked by: —

## Question

Settles the decisions downstream. In particular: does Agnes `Admin` (god-mode on every Agnes authorization check today) see source data beyond the admin's own source rights? May the connection's service identity hold broader rights than any user (it must, for mirror mode)? Are LLM providers and telemetry exports in scope?

## Answer

Decided with the user, 2026-09-30.

1. **Protected against: other Agnes users.** A user never receives, through any Agnes surface, source data the source would not return to that user.
2. **Only where the feature is switched on for that source.** Source-native enforcement is opt-in per source/connection; a source without it keeps today's behaviour (shared identity + Agnes RBAC). → feeds 04.
3. **Agents, delegations, data apps, scheduled runs** read either **as the person they act for** (owner or viewer — never more than that person) **or under an explicit service account**. A service account is a principal an admin creates; a user may switch an agent/data app to a service account **only if an admin has made that service account available to them**; otherwise only an admin can. The choice is visible (UI + audit). → feeds 15.
4. **Admins read source data with their own source rights only** — the Agnes Admin god-mode covers Agnes configuration, not source data. An admin who needs more uses a service account like anyone else. (Resolves 20.)
5. **Trust in the connection's service identity is a per-source choice** (confirmed 2026-09-30). Where the customer allows it, the service identity may hold broader source rights than any user and Agnes is the enforcement point (needed for mirror mode and service-account agents). Where the customer does not (e.g. an HR source), the service identity must not read the protected data at all → that source is passthrough-only. External services (LLM provider, telemetry) receive only what the reading principal may see; content export stays governed by `observability.content_export`.
