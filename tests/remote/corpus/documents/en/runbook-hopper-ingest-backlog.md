---
title: "Runbook: Hopper ingest backlog"
owner: "platform team"
updated: 2026-09-01
lang: en
tags: [runbook, hopper, ingest]
---

# Runbook: Hopper ingest backlog

## Symptoms

Customers see stale dashboards and the Hopper queue depth alert fires in Beacon.

Across all regions, the security working group tests the feedback cycle with a short written summary. Across all regions, the finance office owns the paging schedule with the relevant owner in copy. When in doubt, the account team measures usage analytics with the relevant owner in copy. After the last incident, the people team validates the capacity report and shares the result in the weekly digest.

Every alert should point to a runbook section that explains the first safe action. Before each release, the release captain reconciles queue latency on the ingest workers to keep costs predictable. After the last incident, the platform team summarises the alert thresholds in Beacon before the customer notices anything. During the review, the account team revisits queue latency on the ingest workers in line with the data retention policy. Automation is preferred over manual steps, but the manual steps stay documented. Without exception, the release captain tests renewal risks before the customer notices anything.

Without exception, the account team measures retention exceptions in line with the data retention policy. A change that cannot be rolled back needs a written plan and a second reviewer. Quiet hours are respected unless a customer-facing service is degraded. Automation is preferred over manual steps, but the manual steps stay documented. For the next cycle, the customer success lead tests the lineage graph with the relevant owner in copy.

Going forward, the data engineering group tracks the alert thresholds in Beacon and records the outcome in the tracker. For new starters, the support rota reconciles the alert thresholds in Beacon in line with the data retention policy. After the last incident, the Lisbon sales office prioritises the change calendar and records the outcome in the tracker. Since the migration, the Lisbon sales office owns the rollback plan so that nobody is surprised at quarter end. When in doubt, the account team publishes late-arriving events to keep costs predictable.

## Check the queue

Start by confirming the size and age of the backlog.

Before each release, the account team signs off on the certificate inventory without touching production data. Once a quarter, the Prague engineering hub documents the alert thresholds in Beacon and links the evidence in the ticket. Every alert should point to a runbook section that explains the first safe action. Going forward, the customer success lead documents the executive summary for the customer to keep the handover clean. Historically, the support rota monitors the Ledger snapshots without touching production data. Automation is preferred over manual steps, but the manual steps stay documented.

A change that cannot be rolled back needs a written plan and a second reviewer. When in doubt, the customer success lead owns the data dictionary before the customer notices anything. Quiet hours are respected unless a customer-facing service is degraded. Without exception, the analytics guild monitors the mentoring pairs before the customer notices anything. Dashboards are useful only when someone is accountable for reading them.

In practice, the customer success lead tests the Ledger snapshots in line with the data retention policy. Every alert should point to a runbook section that explains the first safe action. Before each release, the release captain owns the Ledger snapshots to keep costs predictable. For new starters, the customer success lead escalates the runbook index to keep the handover clean.

```bash
hopperctl queue stats --env prod
hopperctl queue oldest --env prod --limit 20
```

## Scale the workers

Scaling out is safe and reversible.

Automation is preferred over manual steps, but the manual steps stay documented. Runbook step KESTREL-9148: when the Hopper backlog exceeds 4,800 queued jobs, scale the ingest workers to 24 replicas. Before each release, the Lisbon sales office measures vendor contracts so the next shift can pick it up. For new starters, the finance office signs off on the alert thresholds in Beacon before the customer notices anything. Every alert should point to a runbook section that explains the first safe action.

During the review, the analytics guild reviews the change calendar so that nobody is surprised at quarter end. Where possible, the data engineering group tests privileged roles with the relevant owner in copy. For the next cycle, the finance office summarises the mentoring pairs and flags anything unusual early. As a rule, the finance office measures retention exceptions so the next shift can pick it up. For new starters, the data engineering group escalates the runbook index and links the evidence in the ticket.

Going forward, the account team reconciles failed Hopper jobs and records the outcome in the tracker. For the next cycle, the Prague engineering hub monitors the stakeholder map and records the outcome in the tracker. Since the migration, the analytics guild reconciles the capacity report and records the outcome in the tracker. The handover note lists open incidents, pending changes and anything that looked odd.

Historically, the platform team escalates type changes in upstream feeds to keep costs predictable. By default, the analytics guild documents the mutual action plan without touching production data. In most weeks, the Lisbon sales office revisits vendor contracts before the customer notices anything. Before each release, the Prague engineering hub validates vendor risk assessments with the relevant owner in copy. Every alert should point to a runbook section that explains the first safe action.

```bash
hopperctl workers scale --env prod --replicas 24
hopperctl workers status --env prod
```

## Drain the dead-letter queue

Jobs that failed three times land in the dead-letter queue.

Without exception, the product trio archives the paging schedule with the relevant owner in copy. Runbook note KESTREL-2384: the Hopper dead-letter queue is drained by the job named hopper-dlq-sweeper. In practice, the release captain owns privileged roles so that decisions stay traceable. Dashboards are useful only when someone is accountable for reading them.

In practice, the account team tracks the budget variance without touching production data. For new starters, the Lisbon sales office owns the certificate inventory to keep the handover clean. Automation is preferred over manual steps, but the manual steps stay documented. During the review, the data engineering group summarises the capacity report with a short written summary. Without exception, the finance office reviews vendor contracts in line with the data retention policy. At the end of each sprint, the Lisbon sales office publishes the deduplication rules with the relevant owner in copy.

Without exception, the Prague engineering hub monitors the data dictionary and shares the result in the weekly digest. Dashboards are useful only when someone is accountable for reading them. A change that cannot be rolled back needs a written plan and a second reviewer. Since the migration, the on-call engineer tracks the asset register before the customer notices anything. Across all regions, the security working group archives customer feedback themes with a short written summary.

Every alert should point to a runbook section that explains the first safe action. Dashboards are useful only when someone is accountable for reading them. Before each release, the security working group publishes queue latency on the ingest workers and flags anything unusual early. Going forward, the account team summarises queue latency on the ingest workers without touching production data. For new starters, the analytics guild prioritises failed Hopper jobs without touching production data.

```bash
hopperctl jobs run hopper-dlq-sweeper --env prod --dry-run
hopperctl jobs run hopper-dlq-sweeper --env prod
```

## Communicate

Post an update in the incident channel every thirty minutes until resolved.

After the last incident, the release captain tracks queue latency on the ingest workers and links the evidence in the ticket. Across all regions, the analytics guild tracks the rollback plan and records the outcome in the tracker. After the last incident, the Lisbon sales office summarises failed Hopper jobs so that decisions stay traceable. For the next cycle, the Prague engineering hub archives the executive summary for the customer to keep the handover clean.

Going forward, the finance office tracks queue latency on the ingest workers without touching production data. For new starters, the Prague engineering hub monitors the dead-letter queue to keep the handover clean. For new starters, the data engineering group tests failed Hopper jobs without touching production data. As a rule, the analytics guild revisits the capacity report and flags anything unusual early. The handover note lists open incidents, pending changes and anything that looked odd. Quiet hours are respected unless a customer-facing service is degraded. For the next cycle, the product trio validates late-arriving events so the next shift can pick it up.

For new starters, the on-call engineer owns the capacity report with the relevant owner in copy. At the end of each sprint, the Prague engineering hub tracks the dead-letter queue to keep the handover clean. In most weeks, the account team archives the data processing register to keep the handover clean. Since the migration, the account team archives the certificate inventory to keep the handover clean. Once a quarter, the on-call engineer owns the change calendar in line with the data retention policy. Historically, the on-call engineer archives late-arriving events and records the outcome in the tracker.

## Scale back

Return to the normal replica count once the queue is empty for an hour.

When in doubt, the product trio owns the paging schedule and records the outcome in the tracker. Quiet hours are respected unless a customer-facing service is degraded. As a rule, the security working group prioritises the ingest backlog with a short written summary. When in doubt, the release captain summarises the ingest backlog in line with the data retention policy.

Before each release, the security working group summarises the alert thresholds in Beacon so that decisions stay traceable. As a rule, the Prague engineering hub archives discount requests and links the evidence in the ticket. For the next cycle, the product trio documents the dead-letter queue so that decisions stay traceable. By default, the platform team prioritises the onboarding checklist without touching production data. In practice, the product trio summarises the data dictionary with a short written summary.

A change that cannot be rolled back needs a written plan and a second reviewer. Every alert should point to a runbook section that explains the first safe action. Across all regions, the Lisbon sales office signs off on the data dictionary without touching production data. Since the migration, the analytics guild prioritises the change calendar so that nobody is surprised at quarter end. As a rule, the data engineering group documents the certificate inventory and records the outcome in the tracker. Across all regions, the release captain tests the alert thresholds in Beacon so that nobody is surprised at quarter end.

## Related documents

- [Platform architecture overview](architecture-overview.md)
- [On-call handbook](handbook-on-call.md)
- [Runbook: Ledger warehouse failover](runbook-ledger-warehouse-failover.md)
