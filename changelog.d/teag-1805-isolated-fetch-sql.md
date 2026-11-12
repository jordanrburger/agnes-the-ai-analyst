### Internal
- **Isolated SQL runner for live data fetched from connected tools.** Fetched
  rows are loaded into typed tables inside a separate short-lived process with
  a clean environment, memory, CPU and file limits, no file, network or
  extension access, and a hard kill at the run deadline. Not reachable yet:
  the live-data path that uses it ships behind `artifact_mcp_live_data`.
