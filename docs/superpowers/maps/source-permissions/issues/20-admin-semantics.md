# 20 — Does the Agnes Admin god-mode apply to source data?

Type: grilling
Status: resolved
Blocked by: 05

## Question

Today `Admin` short-circuits every Agnes authorization check. With source-native permissions, decide whether an admin reads source data as themselves (source decides) or through the connection's service identity, and how admin impersonation / "view as" behaves.

## Answer

Decided in 05 (2026-09-30): with source-native enforcement on, an Agnes Admin reads source data **with their own source rights**, exactly like any user; god-mode applies to Agnes configuration only. Broader reads go through a service account that an admin creates and assigns, visibly and audited. Consequence for the implementation: the `Admin` short-circuit in authorization helpers must not apply to the source verdict layer.
