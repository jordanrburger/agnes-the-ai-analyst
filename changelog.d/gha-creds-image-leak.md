### Fixed
- **Release images no longer contain a short-lived GitHub Actions credential file.** Since the
  Artifact Registry mirror was switched on (2026-10-19), every image built by `release.yml`
  carried the Workload Identity Federation config `gha-creds-*.json` under `/app`. The auth step
  no longer writes that file, `.dockerignore` excludes it, and the build fails if one is present
  in the build context.
