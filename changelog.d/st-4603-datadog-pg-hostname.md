### Fixed
- **Datadog's Postgres metrics no longer mix instances.** The Postgres
  side-car check reported under the container's IP address, which is the same
  on every VM, so one instance's dashboard and Postgres monitors showed other
  instances' database sizes, connections and commits. The check now reports
  under the VM's own hostname. A VM picks this up when it is next recreated.
