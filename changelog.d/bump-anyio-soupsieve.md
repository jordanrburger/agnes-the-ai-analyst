### Fixed
- **Dependency security update: anyio 4.15.1 and soupsieve 2.10.** Closes
  the open Dependabot advisories for anyio (TLS host-name encoding that could
  allow certificate spoofing; process-pool workers blocking on undrained
  stderr) and soupsieve (two polynomial-time ReDoS patterns in selector
  parsing). typing-extensions moves to 4.16.0 as anyio's dependency.
