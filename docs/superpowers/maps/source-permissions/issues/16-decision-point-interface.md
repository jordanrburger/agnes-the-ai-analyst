# 16 — What is the single policy-decision interface every read surface calls, and how do the 13 surfaces migrate to it?

Type: grilling
Status: resolved
Blocked by: 03, 06

## Question

Inputs, outputs (allow / deny / partial with masked or removed columns and filtered rows / reason), caching, how data packages and Agnes table access policies compose with the source verdict, and the order of migration.

## Answer

Decided with the user, 2026-09-30.

1. **One data-access gateway, not a helper surfaces remember to call.** The decision and the read execute in one place: surfaces never receive a source connection, DuckDB secret or token — they ask the gateway, which authorises, picks the identity (user token / admin-granted service account / connection identity in `service` mode), executes, applies mirror filters and masks, and returns rows plus structured reasons (17 §3). A static CI guard (like `tests/test_backend_split_guard.py`) forbids source access outside the gateway.
2. **Composition = the Lean model:** source verdict ∩ Agnes grant (data packages / collections) ∩ Agnes table access policy. Agnes only narrows; packages stay as organisation and narrowing; table access policies stay useful for sources without their own rules.
3. **Migration order:** (1) remote query, MCP tools, chat sandbox — the live-query paths behind TEAG-114; (2) catalog and manifest; (3) knowledge search, digests, collections; (4) data apps and artifacts. **A source may be switched on only once every surface that reads it goes through the gateway** — a half-migrated source is not protected.
