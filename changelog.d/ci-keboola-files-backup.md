### Internal

- CI keeps durable copies of the collected-test lists and the weekly coverage map in Keboola Storage Files (`scripts/ci/keboola_files.py`), so selection history outlives the GitHub artifact retention. Skipped while the Keboola secret is unset; never affects a job.
