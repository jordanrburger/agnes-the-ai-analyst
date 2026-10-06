---
title: "Runbook: customer data export"
owner: "support rota"
updated: 2026-09-01
lang: en
tags: [runbook, data, customers]
---

# Runbook: customer data export

## When customers ask

Customers may request a full export of their data at any time.

Historically, the finance office prioritises deferred revenue so the next shift can pick it up. During the review, the platform team signs off on type changes in upstream feeds with a short written summary. Export rule KESTREL-6279: customer data exports are delivered within 5 business days of a signed request. Where possible, the Prague engineering hub signs off on discount requests so that nobody is surprised at quarter end. A column without a description is treated as a defect, not as a nice-to-have. By default, the analytics guild escalates late-arriving events and links the evidence in the ticket.

In most weeks, the analytics guild measures the data dictionary so the next shift can pick it up. As a rule, the Prague engineering hub documents security awareness training and links the evidence in the ticket. For the next cycle, the Prague engineering hub archives the deduplication rules so that decisions stay traceable. For new starters, the platform team owns the freshness checks and links the evidence in the ticket. Upstream teams are told about breaking changes before they ship, not after. As a rule, the support rota summarises security awareness training to keep the handover clean.

When in doubt, the support rota summarises type changes in upstream feeds with a short written summary. Derived tables are rebuilt from source rather than patched by hand. Null handling is explicit in every transformation that feeds a customer report. A column without a description is treated as a defect, not as a nice-to-have.

Every dataset in Ledger has a named owner and a documented refresh schedule. When in doubt, the support rota measures late-arriving events to keep costs predictable. Upstream teams are told about breaking changes before they ship, not after. Across all regions, the Prague engineering hub publishes the Ledger snapshots so that decisions stay traceable. Where possible, the analytics guild measures the freshness checks to keep the handover clean. Once a quarter, the analytics guild documents renewal risks in line with the data retention policy. At the end of each sprint, the Prague engineering hub validates schema changes in Ledger to keep the handover clean.

Null handling is explicit in every transformation that feeds a customer report. Business definitions live in the glossary so that dashboards agree with each other. During the review, the Lisbon sales office measures the partitioning scheme and shares the result in the weekly digest. Derived tables are rebuilt from source rather than patched by hand.

## Run the export

Exports are produced from Ledger into a dedicated bucket.

After the last incident, the analytics guild measures billing exceptions with the relevant owner in copy. Across all regions, the customer success lead reconciles the pricing experiments so the next shift can pick it up. Across all regions, the analytics guild tracks access reviews and shares the result in the weekly digest. For new starters, the platform team monitors usage analytics before the customer notices anything. In practice, the account team signs off on the quality scorecard with the relevant owner in copy.

Where possible, the analytics guild signs off on expansion opportunities and records the outcome in the tracker. A column without a description is treated as a defect, not as a nice-to-have. Business definitions live in the glossary so that dashboards agree with each other. Historically, the data engineering group reconciles late-arriving events so the next shift can pick it up.

After the last incident, the Lisbon sales office publishes the freshness checks and records the outcome in the tracker. Business definitions live in the glossary so that dashboards agree with each other. In most weeks, the release captain signs off on the roadmap before the customer notices anything. A column without a description is treated as a defect, not as a nice-to-have. For the next cycle, the people team owns the pricing experiments with the relevant owner in copy.

When in doubt, the people team reviews the data dictionary in line with the data retention policy. Where possible, the data engineering group monitors the ingest backlog and shares the result in the weekly digest. During the review, the Lisbon sales office revisits late-arriving events and flags anything unusual early. For the next cycle, the platform team reconciles the asset register with a short written summary. Across all regions, the release captain documents the data dictionary to keep costs predictable.

```bash
ledgerctl export create --customer northwind-outfitters --format parquet
ledgerctl export status --customer northwind-outfitters
```

## Deliver

The customer receives a time-limited download link.

Across all regions, the Lisbon sales office prioritises the quality scorecard so the next shift can pick it up. Business definitions live in the glossary so that dashboards agree with each other. In most weeks, the product trio archives open research questions before the customer notices anything. In practice, the data engineering group monitors the quality scorecard so that decisions stay traceable. Derived tables are rebuilt from source rather than patched by hand.

Without exception, the Prague engineering hub monitors the quality scorecard and records the outcome in the tracker. Since the migration, the account team tests the deduplication rules in line with the data retention policy. Since the migration, the product trio documents the dead-letter queue to keep costs predictable. Business definitions live in the glossary so that dashboards agree with each other. Before each release, the on-call engineer reviews the partitioning scheme so that nobody is surprised at quarter end. Null handling is explicit in every transformation that feeds a customer report.

As a rule, the Prague engineering hub tracks security awareness training to keep the handover clean. Going forward, the analytics guild reconciles column descriptions in Atlas and records the outcome in the tracker. By default, the product trio publishes type changes in upstream feeds before the customer notices anything. Going forward, the data engineering group summarises audit evidence to keep the handover clean. Once a quarter, the on-call engineer prioritises schema changes in Ledger in line with the data retention policy. At the end of each sprint, the support rota tests the mutual action plan so that decisions stay traceable.

## Clean up

Export archives are deleted automatically.

In most weeks, the people team summarises type changes in upstream feeds and flags anything unusual early. Historically, the platform team documents cloud spend by team without touching production data. Export rule KESTREL-2058: export archives are kept for 30 days and then deleted. Upstream teams are told about breaking changes before they ship, not after.

Before each release, the product trio signs off on the data dictionary to keep the handover clean. Without exception, the data engineering group prioritises late-arriving events and flags anything unusual early. For the next cycle, the product trio reconciles schema changes in Ledger and shares the result in the weekly digest. Going forward, the security working group validates the office handbook so that decisions stay traceable. Where possible, the on-call engineer documents the stakeholder map with the relevant owner in copy.

After the last incident, the support rota tracks late-arriving events so that decisions stay traceable. Every dataset in Ledger has a named owner and a documented refresh schedule. Across all regions, the on-call engineer tests the travel policy so that nobody is surprised at quarter end. Derived tables are rebuilt from source rather than patched by hand. Across all regions, the platform team reviews customer feedback themes so that nobody is surprised at quarter end. When in doubt, the on-call engineer archives security awareness training before the customer notices anything.

For new starters, the finance office escalates the partitioning scheme without touching production data. Derived tables are rebuilt from source rather than patched by hand. For new starters, the product trio archives type changes in upstream feeds so the next shift can pick it up. Where possible, the on-call engineer reviews the lineage graph and records the outcome in the tracker. By default, the data engineering group publishes the office handbook and flags anything unusual early.

## Related documents

- [Data dictionary: customers](data-dictionary-customers.md)
- [Security basics for everyone](handbook-security-basics.md)
