### Internal
- A weekly CI cost and quality report (`ci-cost-report.yml`, `scripts/ci/actions_cost.py`) estimates GitHub Actions spend from job minutes, posts it on a standing issue and opens an alarm issue when the monthly run-rate exceeds the `CI_MONTHLY_BUDGET_USD` repository variable.
