# 07 — Which concurrency and time properties must hold, stated as TLA+ invariants?

Type: prototype
Status: resolved
Blocked by: 06, 11

## Question

Model: per-user credential isolation under concurrent requests (the shared-DuckDB-secret counterexample), revocation latency through ACL sync / caches / staleness windows, reauth never falling back to the service identity, derived artifacts built before an ACL change. Accepted limits (local copies) become `EXPECT: violation` configs, matching `formal/` conventions.

## Answer

2026-09-30: `formal/source_permissions/SourceAccess.tla` + six configs, all passing under `formal/run_tlc.sh` (TLA+ tools 1.7.4, the CI pin). Clean: passthrough and mirror designs keep `NoCrossUser`, `BoundedStaleness`, `NoServiceFallback`, `LabelsCheckedAtRead`, `NoCorpusLeak`. `EXPECT: violation` configs pin the three rejected designs (shared credential slot — its trace is exactly the leak measured in 11; service-identity fallback; build-time labels) and the one accepted limit (uploaded session transcripts, 12 §4). Mutation sanity caught and fixed a vacuous `BoundedStaleness` in passthrough mode. The model describes the design; when the gateway is built, its header must map each action to `file:function` and the CI workflow (path-filtered on `formal/**`) keeps it checked. Details: `formal/source_permissions/README.md`.
