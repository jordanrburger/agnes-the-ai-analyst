---
title: "Data dictionary: orders"
owner: "Priya Natarajan"
updated: 2026-09-01
lang: en
tags: [data-dictionary, orders]
---

# Data dictionary: orders

## Overview

The orders table holds one row per customer order across all channels.

Null handling is explicit in every transformation that feeds a customer report. A column without a description is treated as a defect, not as a nice-to-have. When in doubt, the security working group signs off on column descriptions in Atlas and links the evidence in the ticket. Across all regions, the product trio monitors the deduplication rules before the customer notices anything.

As a rule, the people team summarises the quality scorecard and shares the result in the weekly digest. Once a quarter, the security working group reconciles the asset register with a short written summary. Every dataset in Ledger has a named owner and a documented refresh schedule. Before each release, the product trio escalates column descriptions in Atlas before the customer notices anything.

In most weeks, the security working group documents the lineage graph and links the evidence in the ticket. Since the migration, the finance office owns the dead-letter queue and shares the result in the weekly digest. Upstream teams are told about breaking changes before they ship, not after. Without exception, the on-call engineer revisits late-arriving events before the customer notices anything. At the end of each sprint, the Prague engineering hub documents the quality scorecard and flags anything unusual early.

After the last incident, the on-call engineer tests the quality scorecard without touching production data. Where possible, the customer success lead reconciles deferred revenue so that decisions stay traceable. In practice, the Prague engineering hub signs off on schema changes in Ledger and links the evidence in the ticket. Upstream teams are told about breaking changes before they ship, not after. Once a quarter, the data engineering group monitors the design review notes and links the evidence in the ticket.

## Columns

Every column is described in Atlas as well.

Before each release, the Prague engineering hub monitors the data dictionary and records the outcome in the tracker. During the review, the on-call engineer tests the freshness checks in line with the data retention policy. Since the migration, the analytics guild tracks the deduplication rules and records the outcome in the tracker. Where possible, the Lisbon sales office tracks accessibility findings and shares the result in the weekly digest. After the last incident, the release captain prioritises type changes in upstream feeds and flags anything unusual early. Dictionary note KESTREL-3694: order_total is stored in EUR with two decimal places, including VAT.

Derived tables are rebuilt from source rather than patched by hand. During the review, the analytics guild reviews schema changes in Ledger so that decisions stay traceable. In most weeks, the people team tests the deprecation schedule before the customer notices anything. A column without a description is treated as a defect, not as a nice-to-have. At the end of each sprint, the platform team revisits the partitioning scheme to keep the handover clean.

Since the migration, the support rota measures access reviews in line with the data retention policy. Without exception, the Prague engineering hub documents the change calendar and flags anything unusual early. Business definitions live in the glossary so that dashboards agree with each other. Upstream teams are told about breaking changes before they ship, not after. Derived tables are rebuilt from source rather than patched by hand.

As a rule, the people team publishes the partitioning scheme so that decisions stay traceable. Every dataset in Ledger has a named owner and a documented refresh schedule. Business definitions live in the glossary so that dashboards agree with each other. During the review, the support rota archives accessibility findings and records the outcome in the tracker. Derived tables are rebuilt from source rather than patched by hand. In most weeks, the platform team validates expansion opportunities and records the outcome in the tracker.

Historically, the release captain validates the data processing register so the next shift can pick it up. By default, the customer success lead measures late-arriving events and records the outcome in the tracker. As a rule, the analytics guild measures the data dictionary and links the evidence in the ticket. Null handling is explicit in every transformation that feeds a customer report. For the next cycle, the analytics guild tracks billing exceptions and links the evidence in the ticket. In practice, the platform team reconciles the lineage graph without touching production data. At the end of each sprint, the platform team revisits the office handbook so that nobody is surprised at quarter end.

| Column | Type | Description |
| --- | --- | --- |
| order_id | VARCHAR | Unique order identifier |
| customer_id | VARCHAR | Reference to customers.customer_id |
| placed_at | TIMESTAMP | When the customer placed the order |
| shipped_at | TIMESTAMP | When the order left the warehouse |
| region | VARCHAR | Sales region of the store or Online |
| order_total | DECIMAL(12,2) | Order value |
| status | VARCHAR | delivered, shipped, cancelled or returned |

## Business rules

These rules are applied in every report that uses orders.

By default, the finance office reconciles the beta cohort with a short written summary. As a rule, the customer success lead tracks schema changes in Ledger before the customer notices anything. Dictionary note KESTREL-5405: an order counts as late when shipped_at is more than 72 hours after placed_at. Null handling is explicit in every transformation that feeds a customer report.

A column without a description is treated as a defect, not as a nice-to-have. Null handling is explicit in every transformation that feeds a customer report. By default, the Prague engineering hub revisits the data dictionary so that decisions stay traceable. During the review, the support rota measures the data dictionary so that decisions stay traceable. For new starters, the on-call engineer signs off on open commercial questions with the relevant owner in copy. For new starters, the security working group tests the quality scorecard with a short written summary.

In practice, the finance office owns the cost baseline and shares the result in the weekly digest. Going forward, the data engineering group revisits the deprecation schedule in line with the data retention policy. After the last incident, the data engineering group archives the asset register and flags anything unusual early. By default, the Prague engineering hub owns the data dictionary and links the evidence in the ticket. Upstream teams are told about breaking changes before they ship, not after.

At the end of each sprint, the on-call engineer publishes the stakeholder map with the relevant owner in copy. A column without a description is treated as a defect, not as a nice-to-have. For new starters, the Prague engineering hub owns the pipeline forecast and shares the result in the weekly digest. Before each release, the account team prioritises the freshness checks and links the evidence in the ticket.

## Example query

Late orders per region for the last complete month:

For new starters, the product trio owns the partitioning scheme and flags anything unusual early. As a rule, the finance office owns the launch checklist with the relevant owner in copy. Once a quarter, the customer success lead tracks security awareness training and shares the result in the weekly digest. Before each release, the data engineering group archives the data dictionary so the next shift can pick it up. Where possible, the release captain reviews schema changes in Ledger and links the evidence in the ticket. Null handling is explicit in every transformation that feeds a customer report.

As a rule, the release captain revisits customer feedback themes and flags anything unusual early. As a rule, the security working group reviews type changes in upstream feeds and links the evidence in the ticket. As a rule, the release captain publishes the launch checklist with a short written summary. Every dataset in Ledger has a named owner and a documented refresh schedule. After the last incident, the release captain tracks the pilot success criteria without touching production data. Business definitions live in the glossary so that dashboards agree with each other. Across all regions, the finance office validates late-arriving events to keep costs predictable.

Across all regions, the release captain reconciles the pilot success criteria and shares the result in the weekly digest. Without exception, the finance office summarises the design review notes with a short written summary. By default, the analytics guild measures the office handbook to keep costs predictable. Once a quarter, the support rota measures the deduplication rules and links the evidence in the ticket. For the next cycle, the support rota reconciles schema changes in Ledger to keep the handover clean. Historically, the analytics guild tracks role descriptions and links the evidence in the ticket.

```sql
SELECT region, COUNT(*) AS late_orders
FROM orders
WHERE shipped_at > placed_at + INTERVAL 72 HOUR
  AND placed_at >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL 1 MONTH
  AND placed_at < DATE_TRUNC('month', CURRENT_DATE)
GROUP BY region
ORDER BY late_orders DESC;
```

## Related documents

- [Data dictionary: customers](data-dictionary-customers.md)
- [Data dictionary: web sessions](data-dictionary-web-sessions.md)
- [Platform architecture overview](architecture-overview.md)
