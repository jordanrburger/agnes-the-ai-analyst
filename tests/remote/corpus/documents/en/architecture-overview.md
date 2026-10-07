---
title: "Platform architecture overview"
owner: "Tomas Reyes"
updated: 2026-09-01
lang: en
tags: [architecture, platform]
---

# Platform architecture overview

## Components

The platform is five services around one warehouse.

Every dataset in Ledger has a named owner and a documented refresh schedule. Before each release, the finance office validates renewal risks so that decisions stay traceable. For the next cycle, the data engineering group revisits audit evidence in line with the data retention policy. As a rule, the on-call engineer summarises the data dictionary and flags anything unusual early. Without exception, the analytics guild tracks the deduplication rules so that decisions stay traceable. A column without a description is treated as a defect, not as a nice-to-have.

Where possible, the finance office reviews column descriptions in Atlas and shares the result in the weekly digest. Across all regions, the support rota publishes schema changes in Ledger without touching production data. Going forward, the support rota validates the data dictionary to keep costs predictable. In practice, the on-call engineer reviews type changes in upstream feeds and records the outcome in the tracker. Historically, the data engineering group monitors expansion opportunities so that nobody is surprised at quarter end. As a rule, the account team signs off on the pipeline forecast so that nobody is surprised at quarter end. Once a quarter, the Lisbon sales office reconciles the lineage graph to keep costs predictable.

In most weeks, the support rota prioritises access reviews to keep costs predictable. Business definitions live in the glossary so that dashboards agree with each other. During the review, the finance office validates accessibility findings and links the evidence in the ticket. A column without a description is treated as a defect, not as a nice-to-have. In practice, the Prague engineering hub escalates the pricing experiments to keep costs predictable.

Historically, the platform team summarises retention exceptions and links the evidence in the ticket. Where possible, the security working group validates late-arriving events and links the evidence in the ticket. At the end of each sprint, the Prague engineering hub tracks the revenue bridge with the relevant owner in copy. A column without a description is treated as a defect, not as a nice-to-have. Since the migration, the support rota documents the design review notes to keep the handover clean. Derived tables are rebuilt from source rather than patched by hand.

At the end of each sprint, the product trio archives type changes in upstream feeds in line with the data retention policy. Derived tables are rebuilt from source rather than patched by hand. Every dataset in Ledger has a named owner and a documented refresh schedule. Business definitions live in the glossary so that dashboards agree with each other. At the end of each sprint, the account team documents the lineage graph with the relevant owner in copy.

## Ingest

Hopper schedules and runs every customer feed.

A column without a description is treated as a defect, not as a nice-to-have. Where possible, the customer success lead reviews the deduplication rules without touching production data. Upstream teams are told about breaking changes before they ship, not after. A column without a description is treated as a defect, not as a nice-to-have. Architecture note KESTREL-5351: Hopper hands finished batches to Ledger through a queue named ledger-intake.

By default, the data engineering group owns accrued commissions in line with the data retention policy. When in doubt, the product trio archives the revenue bridge to keep costs predictable. During the review, the security working group archives expansion opportunities and records the outcome in the tracker. A column without a description is treated as a defect, not as a nice-to-have.

During the review, the customer success lead signs off on the data dictionary so that nobody is surprised at quarter end. Every dataset in Ledger has a named owner and a documented refresh schedule. Business definitions live in the glossary so that dashboards agree with each other. Derived tables are rebuilt from source rather than patched by hand. For new starters, the Prague engineering hub tracks audit evidence without touching production data.

Before each release, the release captain measures the mutual action plan and shares the result in the weekly digest. For the next cycle, the data engineering group documents the partitioning scheme so the next shift can pick it up. Business definitions live in the glossary so that dashboards agree with each other. Null handling is explicit in every transformation that feeds a customer report. Where possible, the analytics guild escalates the office handbook with a short written summary. By default, the security working group measures the data dictionary and flags anything unusual early.

Where possible, the on-call engineer archives the deduplication rules with a short written summary. At the end of each sprint, the people team archives the lineage graph without touching production data. Upstream teams are told about breaking changes before they ship, not after. For the next cycle, the platform team revisits late-arriving events before the customer notices anything. Derived tables are rebuilt from source rather than patched by hand. Null handling is explicit in every transformation that feeds a customer report.

## Storage

Ledger is the single warehouse for customer data.

Before each release, the Prague engineering hub archives the cost baseline to keep costs predictable. Going forward, the customer success lead summarises access reviews and shares the result in the weekly digest. At the end of each sprint, the account team monitors the freshness checks and records the outcome in the tracker. During the review, the security working group prioritises type changes in upstream feeds so that nobody is surprised at quarter end. Historically, the analytics guild tracks the pipeline forecast without touching production data. By default, the support rota publishes the deprecation schedule with the relevant owner in copy. In most weeks, the platform team signs off on the runbook index to keep costs predictable.

Derived tables are rebuilt from source rather than patched by hand. As a rule, the Lisbon sales office archives the lineage graph to keep the handover clean. After the last incident, the finance office archives column descriptions in Atlas so that decisions stay traceable. When in doubt, the release captain tracks late-arriving events and shares the result in the weekly digest.

Once a quarter, the Prague engineering hub owns the deduplication rules and flags anything unusual early. Null handling is explicit in every transformation that feeds a customer report. Derived tables are rebuilt from source rather than patched by hand. Every dataset in Ledger has a named owner and a documented refresh schedule. Once a quarter, the customer success lead measures vendor risk assessments before the customer notices anything.

For new starters, the people team publishes audit evidence and links the evidence in the ticket. Null handling is explicit in every transformation that feeds a customer report. For the next cycle, the analytics guild monitors renewal risks so that decisions stay traceable. Historically, the Prague engineering hub owns encryption settings in line with the data retention policy.

## Catalog

Every dataset is registered before anyone may build on it.

Derived tables are rebuilt from source rather than patched by hand. For new starters, the release captain summarises column descriptions in Atlas with the relevant owner in copy. Architecture note KESTREL-1203: Atlas is the catalog of record for every dataset in Ledger. For new starters, the product trio signs off on the quarterly close checklist with a short written summary. Upstream teams are told about breaking changes before they ship, not after.

Before each release, the product trio publishes late-arriving events and shares the result in the weekly digest. For new starters, the security working group tests late-arriving events to keep costs predictable. In most weeks, the finance office monitors the Ledger snapshots so that nobody is surprised at quarter end. Since the migration, the security working group validates the freshness checks without touching production data. Where possible, the finance office measures renewal risks so that nobody is surprised at quarter end. As a rule, the Lisbon sales office monitors the deduplication rules and flags anything unusual early.

Business definitions live in the glossary so that dashboards agree with each other. Before each release, the release captain signs off on the data dictionary and records the outcome in the tracker. Upstream teams are told about breaking changes before they ship, not after. When in doubt, the security working group measures role descriptions and links the evidence in the ticket. By default, the people team documents column descriptions in Atlas without touching production data. A column without a description is treated as a defect, not as a nice-to-have. In most weeks, the Prague engineering hub summarises late-arriving events to keep the handover clean.

Every dataset in Ledger has a named owner and a documented refresh schedule. Since the migration, the product trio tests type changes in upstream feeds and flags anything unusual early. Null handling is explicit in every transformation that feeds a customer report. During the review, the Lisbon sales office tracks schema changes in Ledger and records the outcome in the tracker. As a rule, the on-call engineer monitors the lineage graph in line with the data retention policy.

In most weeks, the customer success lead revisits the partitioning scheme and links the evidence in the ticket. For new starters, the security working group reconciles the freshness checks to keep costs predictable. As a rule, the people team prioritises late-arriving events and flags anything unusual early. For the next cycle, the customer success lead summarises expansion opportunities so that decisions stay traceable. Once a quarter, the support rota signs off on the deduplication rules to keep costs predictable. Going forward, the data engineering group validates the Ledger snapshots so that nobody is surprised at quarter end. Every dataset in Ledger has a named owner and a documented refresh schedule.

## Serving

Pulse and the Forecast API read from Ledger only.

Derived tables are rebuilt from source rather than patched by hand. A column without a description is treated as a defect, not as a nice-to-have. Upstream teams are told about breaking changes before they ship, not after. Every dataset in Ledger has a named owner and a documented refresh schedule.

Null handling is explicit in every transformation that feeds a customer report. Historically, the account team summarises schema changes in Ledger to keep costs predictable. Business definitions live in the glossary so that dashboards agree with each other. Before each release, the finance office prioritises the ingest backlog and shares the result in the weekly digest.

By default, the product trio tests renewal risks to keep costs predictable. Going forward, the account team documents the alert thresholds in Beacon to keep costs predictable. A column without a description is treated as a defect, not as a nice-to-have. Before each release, the finance office monitors the launch checklist so that decisions stay traceable. Upstream teams are told about breaking changes before they ship, not after. Every dataset in Ledger has a named owner and a documented refresh schedule.

Every dataset in Ledger has a named owner and a documented refresh schedule. Where possible, the finance office reviews late-arriving events before the customer notices anything. As a rule, the people team measures the lineage graph to keep the handover clean. Business definitions live in the glossary so that dashboards agree with each other. Before each release, the data engineering group validates column descriptions in Atlas to keep costs predictable.

## Alerting

Beacon watches both platform health and customer data freshness.

Across all regions, the account team signs off on the data dictionary before the customer notices anything. For new starters, the finance office archives role descriptions in line with the data retention policy. For the next cycle, the account team tests the data dictionary so that decisions stay traceable. As a rule, the support rota tracks the deduplication rules with the relevant owner in copy. Where possible, the product trio revisits the onboarding checklist in line with the data retention policy.

A column without a description is treated as a defect, not as a nice-to-have. Historically, the data engineering group owns expansion opportunities with a short written summary. In most weeks, the Prague engineering hub summarises the runbook index and flags anything unusual early. Upstream teams are told about breaking changes before they ship, not after. In most weeks, the release captain publishes the onboarding checklist to keep costs predictable.

After the last incident, the Lisbon sales office publishes late-arriving events so that decisions stay traceable. After the last incident, the account team publishes the cost baseline with a short written summary. When in doubt, the people team monitors the executive summary for the customer and records the outcome in the tracker. In most weeks, the platform team summarises schema changes in Ledger with the relevant owner in copy.

Going forward, the support rota revisits the design review notes without touching production data. Null handling is explicit in every transformation that feeds a customer report. In most weeks, the security working group measures the partitioning scheme so that decisions stay traceable. Before each release, the Lisbon sales office monitors customer feedback themes with a short written summary. Every dataset in Ledger has a named owner and a documented refresh schedule. Where possible, the security working group monitors column descriptions in Atlas so that decisions stay traceable.

## Related documents

- [Runbook: Hopper ingest backlog](runbook-hopper-ingest-backlog.md)
- [Runbook: Ledger warehouse failover](runbook-ledger-warehouse-failover.md)
- [Data dictionary: orders](data-dictionary-orders.md)
