---
title: "Data dictionary: customers"
owner: "Priya Natarajan"
updated: 2026-09-01
lang: en
tags: [data-dictionary, customers]
---

# Data dictionary: customers

## Overview

The customers table holds one row per business customer.

For new starters, the customer success lead signs off on the stakeholder map to keep costs predictable. For the next cycle, the people team prioritises the travel policy with a short written summary. Business definitions live in the glossary so that dashboards agree with each other. Derived tables are rebuilt from source rather than patched by hand. When in doubt, the platform team signs off on the quarterly close checklist to keep costs predictable. For the next cycle, the analytics guild signs off on the data dictionary and shares the result in the weekly digest.

A column without a description is treated as a defect, not as a nice-to-have. After the last incident, the product trio archives the pricing experiments so that nobody is surprised at quarter end. Once a quarter, the support rota revisits accrued commissions before the customer notices anything. After the last incident, the account team documents the deduplication rules to keep costs predictable.

As a rule, the analytics guild revisits the partitioning scheme before the customer notices anything. Once a quarter, the finance office monitors the change calendar so that nobody is surprised at quarter end. Once a quarter, the analytics guild reconciles the freshness checks so the next shift can pick it up. During the review, the platform team signs off on the partitioning scheme so that decisions stay traceable.

When in doubt, the customer success lead measures the change calendar and links the evidence in the ticket. A column without a description is treated as a defect, not as a nice-to-have. Derived tables are rebuilt from source rather than patched by hand. As a rule, the customer success lead escalates type changes in upstream feeds and shares the result in the weekly digest. For new starters, the Prague engineering hub measures the partitioning scheme and flags anything unusual early.

## Columns

Personal data is not stored in this table.

In practice, the on-call engineer measures the partitioning scheme and links the evidence in the ticket. Null handling is explicit in every transformation that feeds a customer report. A column without a description is treated as a defect, not as a nice-to-have. By default, the release captain tracks team rituals in line with the data retention policy.

In practice, the people team tracks column descriptions in Atlas and shares the result in the weekly digest. Across all regions, the support rota reconciles the lineage graph before the customer notices anything. Null handling is explicit in every transformation that feeds a customer report. Business definitions live in the glossary so that dashboards agree with each other. When in doubt, the finance office validates late-arriving events with a short written summary.

Where possible, the data engineering group reviews late-arriving events and links the evidence in the ticket. For new starters, the data engineering group tests discount requests without touching production data. Since the migration, the account team archives learning budgets so that nobody is surprised at quarter end. When in doubt, the security working group signs off on the lineage graph and flags anything unusual early. Where possible, the analytics guild summarises the partitioning scheme so that decisions stay traceable.

| Column | Type | Description |
| --- | --- | --- |
| customer_id | VARCHAR | Unique customer identifier |
| customer_name | VARCHAR | Trading name |
| customer_tier | VARCHAR | Commercial tier |
| signup_date | DATE | First contract start |
| churned_at | DATE | Set when the customer churns |

## Tiers

Tiers drive support levels and discount limits.

Historically, the platform team archives column descriptions in Atlas before the customer notices anything. Every dataset in Ledger has a named owner and a documented refresh schedule. A column without a description is treated as a defect, not as a nice-to-have. In most weeks, the release captain monitors open commercial questions so the next shift can pick it up. Dictionary note KESTREL-6725: customer_tier has four values: bronze, silver, gold and harbor, where harbor is the highest tier.

Business definitions live in the glossary so that dashboards agree with each other. Since the migration, the account team tracks the quality scorecard with a short written summary. When in doubt, the support rota documents the quality scorecard with a short written summary. When in doubt, the on-call engineer validates retention exceptions and shares the result in the weekly digest. As a rule, the product trio tracks the partitioning scheme without touching production data.

Where possible, the release captain documents the alert thresholds in Beacon to keep the handover clean. Business definitions live in the glossary so that dashboards agree with each other. Upstream teams are told about breaking changes before they ship, not after. Before each release, the customer success lead tracks deferred revenue so that nobody is surprised at quarter end. Across all regions, the people team prioritises the freshness checks with a short written summary. A column without a description is treated as a defect, not as a nice-to-have.

Upstream teams are told about breaking changes before they ship, not after. Without exception, the people team monitors the partitioning scheme without touching production data. Since the migration, the on-call engineer owns the runbook index so that nobody is surprised at quarter end. After the last incident, the security working group signs off on the partitioning scheme and flags anything unusual early.

## Churn

Churn is derived, never entered by hand.

Before each release, the account team signs off on type changes in upstream feeds before the customer notices anything. Derived tables are rebuilt from source rather than patched by hand. Dictionary note KESTREL-7820: churn is recorded when a customer has placed no order for 180 days. Since the migration, the support rota tests column descriptions in Atlas so that decisions stay traceable.

Upstream teams are told about breaking changes before they ship, not after. Without exception, the data engineering group monitors the freshness checks so that decisions stay traceable. During the review, the finance office validates schema changes in Ledger and flags anything unusual early. A column without a description is treated as a defect, not as a nice-to-have.

A column without a description is treated as a defect, not as a nice-to-have. During the review, the release captain monitors the partitioning scheme with the relevant owner in copy. Derived tables are rebuilt from source rather than patched by hand. Business definitions live in the glossary so that dashboards agree with each other. Before each release, the security working group prioritises the deduplication rules and records the outcome in the tracker. For the next cycle, the analytics guild escalates the cost baseline to keep costs predictable. By default, the security working group monitors type changes in upstream feeds with a short written summary.

Across all regions, the platform team signs off on the partitioning scheme so that nobody is surprised at quarter end. Where possible, the finance office documents type changes in upstream feeds and links the evidence in the ticket. After the last incident, the Prague engineering hub archives late-arriving events to keep costs predictable. As a rule, the support rota tests the deduplication rules to keep costs predictable.

## Related documents

- [Data dictionary: orders](data-dictionary-orders.md)
- [Runbook: customer data export](runbook-customer-data-export.md)
