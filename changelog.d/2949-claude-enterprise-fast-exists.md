### Fixed
- **The Activity center no longer stalls on Claude Enterprise data.** Checking whether a Claude Enterprise
  table has synced listed every view in the analytics database, which took 40 to 55 seconds and about
  1.5 GB of memory per request on a large instance and could run an API replica out of memory. The check
  now probes the one view.
