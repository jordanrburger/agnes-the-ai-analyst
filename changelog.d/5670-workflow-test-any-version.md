### Added
- **Test a workflow version before you activate it.** Behind the new
  `workflow_version_test_runs` switch (off by default, needs `agent_workflows`),
  the owner and the workflow's Editors can start a test run of any saved
  version, not only the active one: **Test this version** in a version's menu
  on the Definition tab, **Test version N** on the Runs tab of a workflow with
  no active version, `agnes workflow test-run WORKFLOW --version N`, the
  `version` field of `POST /api/workflows/{id}/test-runs` and of the MCP
  `workflow_test_run` tool. Reads run for real with the owner's access, every
  write is only simulated and shown, approvals are not asked and a step for a
  person asks whoever started the test. A version that is not active is
  tested only when its readiness check shows no problem except the
  data-sharing acknowledgements; the run lists those data-sharing sentences
  under "Where data would go", and activating still asks the owner to
  confirm each one. A version that starts from a form opens its form first.
  Turning the switch off returns to testing only the active version, by the
  owner only. See [Workflows](/documentation/workflows).
