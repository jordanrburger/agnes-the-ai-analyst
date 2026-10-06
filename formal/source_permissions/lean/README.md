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

The model maps onto `modes.py` as follows: `mode_in_view`,
`physical_target`, `passthrough_physical_targets`, `shared_passthrough_ids`
and `_resolve`, used through `EnforcementSnapshot.resolution` and
`ModeResolver.mode`. `Row.own` is a row's mode before sharing. `Row.target` is
`physical_target()`: (project or default project, dataset, table),
lower-cased; `proj = none` when the data project cannot be resolved, and it
then matches any project.

| Property | Theorem |
|---|---|
| A row whose own mode is passthrough protects its physical table: no other row over a matching target reads as service | `protected_target_never_service` |
| Registering a row never widens another (why registration skips the widen check) | `register_never_widens` |
| Raising one row to passthrough never lowers another row's mode (the monotonicity the widen check relies on) | `raise_monotone` |

Sharing is one step: only a row whose own mode is passthrough protects a
target, and `matches` is not transitive once a project is unknown. The two
`example`s over `pa`, `pb`, `pc` witness that the rule still leaves no service
row over a protected target: `pa` (unknown project) is drawn into passthrough
by `pb`, while `pc` (another project) correctly stays service. `sharesWith_raise`
is the lemma `raise_monotone` is built on.

What is proved is the decision rule only.

Assumption the proofs cannot reach: `physical_target` over-approximates
BigQuery's own name resolution, so two rows BigQuery reads as the same table
always match. A project given as a number breaks it; the service-statement
check refuses project numbers.

Rows whose own mode cannot be resolved are not modelled: `_resolve` gives
them no mode and refuses them and every row sharing their target
(`enforcement_unresolvable`), which is stricter than `passthrough`.
