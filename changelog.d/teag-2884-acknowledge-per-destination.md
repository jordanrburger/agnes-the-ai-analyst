### Changed
- **Activating a workflow asks for one acknowledgement per place its data may reach, not one per table.** The activation dialog, the readiness check, `agnes workflow readiness` and MCP `workflow_readiness` list each destination once with every table, collection, web page or other source that may land there, so a workflow that reads four tables and writes to two artifacts takes two ticks instead of eight. Tables are named by their readable name; an uploaded file's table by the file's name instead of its generated id. An acknowledgement covers exactly the sources listed: a source added to that place later asks again, and pair ids from earlier activations and scripts still count. The test run's **Where data would go** lists each place once too. TEAG-2884. See [What you acknowledge](/documentation/workflow-data).

### Fixed
- **A readiness problem about an agent step's table that is not registered says how to fix it** (pick the agent's tables from the catalog in the designer).
