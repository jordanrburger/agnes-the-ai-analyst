# Local notes - Northwind Outfitters analysis

## Data rules I keep forgetting

- Net revenue excludes cancelled and returned orders; GMV keeps returned orders.
- The support_tickets column is `first_response_at`, not `first_reply_at`.
- Finance wants channel revenue splits rounded to whole euros (AGNX-5301).
- Enterprise customers pay by invoice on 30-day terms, so collected cash trails net revenue by about a month (AGNX-5302).

## Team conventions

- Weekly KPI summaries go to `reports/weekly-kpis-<week-start>.md` and end with the KPI digest line.
- Critical tickets have a 4 hour first-response target around the clock; weekend coverage is the usual gap (AGNX-5303).
- Campaign click-through rate is weighted by impressions, never an average of campaign rates.

## Contacts

- Kestrel Analytics data council meets every Tuesday; change requests go there.
- Questions about the Northwind Outfitters CRM flag `is_active` go to crm-team@example.com.
