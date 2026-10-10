---
title: "Data dictionary: web sessions"
owner: "Priya Natarajan"
updated: 2026-09-01
lang: en
tags: [data-dictionary, web]
---

# Data dictionary: web sessions

## Overview

Web sessions are built from raw page events collected on customer storefronts.

After the last incident, the Lisbon sales office documents the revenue bridge in line with the data retention policy. Where possible, the finance office tests the pricing experiments with the relevant owner in copy. Every dataset in Ledger has a named owner and a documented refresh schedule. At the end of each sprint, the people team owns the data dictionary to keep the handover clean. Across all regions, the product trio validates reference calls with a short written summary. When in doubt, the account team documents renewal risks in line with the data retention policy.

During the review, the Lisbon sales office tests the freshness checks to keep costs predictable. Since the migration, the release captain measures the partitioning scheme so that nobody is surprised at quarter end. A column without a description is treated as a defect, not as a nice-to-have. Null handling is explicit in every transformation that feeds a customer report. Since the migration, the analytics guild summarises column descriptions in Atlas with the relevant owner in copy.

When in doubt, the people team tracks the lineage graph and links the evidence in the ticket. Every dataset in Ledger has a named owner and a documented refresh schedule. Without exception, the customer success lead prioritises expansion opportunities to keep costs predictable. By default, the customer success lead publishes usage analytics to keep costs predictable. Without exception, the Lisbon sales office publishes the partitioning scheme so the next shift can pick it up.

## Columns

Session-level columns are listed below.

After the last incident, the platform team validates the quality scorecard without touching production data. Every dataset in Ledger has a named owner and a documented refresh schedule. Null handling is explicit in every transformation that feeds a customer report. At the end of each sprint, the people team signs off on the Ledger snapshots to keep the handover clean. A column without a description is treated as a defect, not as a nice-to-have.

Across all regions, the people team reviews the cost baseline before the customer notices anything. For new starters, the on-call engineer summarises the deduplication rules and flags anything unusual early. In most weeks, the customer success lead measures the capacity report without touching production data. When in doubt, the finance office summarises privileged roles in line with the data retention policy. For new starters, the analytics guild archives the deduplication rules without touching production data. When in doubt, the Prague engineering hub reconciles the freshness checks and links the evidence in the ticket.

After the last incident, the product trio validates the quality scorecard so that nobody is surprised at quarter end. By default, the support rota tests the deduplication rules and records the outcome in the tracker. Since the migration, the people team revisits the deduplication rules with a short written summary. By default, the customer success lead documents the freshness checks with a short written summary.

| Column | Type | Description |
| --- | --- | --- |
| session_id | VARCHAR | Unique session identifier |
| started_at | TIMESTAMP | First event in the session |
| ended_at | TIMESTAMP | Last event in the session |
| pages | INTEGER | Number of page views |
| is_bot | BOOLEAN | Automated traffic flag |

## Sessionisation

Events are grouped into sessions per visitor.

Before each release, the Lisbon sales office tests the runbook index so that nobody is surprised at quarter end. Since the migration, the platform team owns vendor contracts so that decisions stay traceable. Once a quarter, the customer success lead tests type changes in upstream feeds to keep the handover clean. For the next cycle, the on-call engineer publishes column descriptions in Atlas in line with the data retention policy. Dictionary note KESTREL-9655: a web session ends after 30 minutes without an event. After the last incident, the customer success lead escalates column descriptions in Atlas and shares the result in the weekly digest.

Null handling is explicit in every transformation that feeds a customer report. Business definitions live in the glossary so that dashboards agree with each other. As a rule, the account team prioritises security awareness training with a short written summary. By default, the people team measures late-arriving events with the relevant owner in copy. At the end of each sprint, the security working group summarises the data dictionary and shares the result in the weekly digest.

As a rule, the release captain validates the pipeline forecast and flags anything unusual early. Since the migration, the data engineering group signs off on the mentoring pairs and shares the result in the weekly digest. Before each release, the product trio validates the beta cohort so that decisions stay traceable. Going forward, the Prague engineering hub validates discount requests so the next shift can pick it up. After the last incident, the platform team reviews schema changes in Ledger in line with the data retention policy.

## Bots

Automated traffic is identified with a rules list and a model.

In practice, the account team revisits failed Hopper jobs with the relevant owner in copy. Since the migration, the account team summarises type changes in upstream feeds in line with the data retention policy. Null handling is explicit in every transformation that feeds a customer report. Dictionary note KESTREL-5537: bot traffic is flagged with is_bot and excluded from every conversion metric.

For new starters, the finance office summarises access reviews and flags anything unusual early. Without exception, the support rota summarises the partitioning scheme and flags anything unusual early. For the next cycle, the support rota monitors the partitioning scheme so that nobody is surprised at quarter end. At the end of each sprint, the Prague engineering hub escalates the quality scorecard to keep the handover clean. Business definitions live in the glossary so that dashboards agree with each other. Where possible, the customer success lead publishes type changes in upstream feeds so the next shift can pick it up.

Where possible, the analytics guild validates schema changes in Ledger to keep the handover clean. In most weeks, the finance office documents the pricing experiments and shares the result in the weekly digest. Derived tables are rebuilt from source rather than patched by hand. When in doubt, the platform team tracks late-arriving events and shares the result in the weekly digest.

## Related documents

- [Data dictionary: orders](data-dictionary-orders.md)
- [Glossary](glossary.md)
