### Changed
- A workflow's readiness check now says where the version stands: "ACTIVE, all performed checks pass", "READY to activate" or "NEEDS ATTENTION", instead of calling the running version "not ready". The designer agent, the CLI, the MCP tool and the Readiness tab heading all use the new `readiness_state` field; the exit code of `agnes workflow readiness` is unchanged.
