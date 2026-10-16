### Internal

- The nightly CI run records which product files each test executes and stores the map in Keboola Storage (`test_coverage`); `scripts/ci/flakiness_score.py` scores tests by flakiness from the stored history and suggests quarantine entries without editing them; `scripts/ci/shadow_recall.py` and a weekly workflow replay the test selector over recorded full runs and post change-level and test-level recall to one tracking issue. All three skip while the Keboola configuration is absent.
