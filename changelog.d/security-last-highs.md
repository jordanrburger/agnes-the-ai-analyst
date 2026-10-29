### Fixed

- The last open high Dependabot alerts are cleared: `cryptography` 50.0.2 and `filelock` 4.2.4 are locked, and `seroval` is held on its patched 1.6 line in the web app. `filelock` 3.30 and later refuse a fork while another thread takes or releases a lock, so the SharePoint convert pool now retries a worker start that hits that guard instead of the dependency being held back.
