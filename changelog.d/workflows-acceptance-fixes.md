### Fixed
- Workflows: a connection binding is resolved the same way by the readiness check and when a run sends (source id first, else exact name), a bare `trigger: manual` is accepted, connection bindings no longer raise an "unused binding" warning, and the workflow-designer example now ships ready to activate.
- Workflows: the list shows Active, Paused or Draft for every workflow, the Activate button is disabled with the reason while the readiness check is red, and a failed live connection check names the real cause instead of "ExceptionGroup".
