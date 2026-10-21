### Internal

- The CI cost and quality report (`ci-cost-report.yml`) now also runs every day over a 1-day window and posts a "CI daily" Slack message next to the Monday "CI weekly" one; a manual run takes the window length as the `days` input.
- The report recognises jobs on the self-hosted runner scale sets, whose labels carry no `self-hosted` marker: they no longer count as GitHub-hosted spend, and their minutes are listed separately.
