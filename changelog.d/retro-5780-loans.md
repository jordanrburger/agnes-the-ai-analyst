### Fixed
- A workflow step that runs a borrowed agent can now use its tools instead of being rejected as unauthenticated.
- Activating a workflow no longer goes through, or leaves a copy of the lent agent behind, when the lender withdrew the loan or it expired while the activation was being checked.
- Readiness no longer reports a borrowed approver agent as ready when its instructions are too long or its model is unsupported, which made every approval fail at run time.
- A lent agent that has a saved execution profile can now be activated in a workflow; before, activation refused it as "changed".
