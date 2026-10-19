### Internal

- Added a flaky-test quarantine (`tests/quarantine.json`, `scripts/ci/quarantine.py`): quarantined tests still run in pull-request and merge-queue CI but no longer fail the job, are listed in the step summary and expire after at most 30 days. The CI owner is named once in the list and in `.github/CODEOWNERS`.
