# Source permissions: Lean proofs

    cd formal/source_permissions/lean && lake build

Toolchain pinned in `lean-toolchain`; core Lean only, no Mathlib. CI builds
it in `.github/workflows/formal-models.yml` (job `lean`).

## `SourcePermissions/ModeResolution.lean`

The rule `src/source_access/modes.py` uses to decide whether a BigQuery
registry row reads as `service` or `passthrough`: a row's own mode (table
override, else its connection, else the default connection, else `service`),
raised to `passthrough` when another row whose own mode is `passthrough`
names the same physical table.

| Property | Theorem |
|---|---|
| A row whose own mode is passthrough protects its physical table: no other row over a matching target reads as service | `protected_target_never_service` |
| Registering a row never widens another (why registration skips the widen check) | `register_never_widens` |
| Raising one row to passthrough never lowers another row's mode (the monotonicity the widen check relies on) | `raise_monotone` |

Assumption the proofs cannot reach: `physical_target` over-approximates
BigQuery's own name resolution, so two rows BigQuery reads as the same table
always match. A project given as a number breaks it; the service-statement
check refuses project numbers.

Rows whose own mode cannot be resolved are not modelled: `_resolve` gives
them no mode and refuses them and every row sharing their target
(`enforcement_unresolvable`), which is stricter than `passthrough`.
