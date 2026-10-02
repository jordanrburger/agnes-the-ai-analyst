---
name: northwind-revenue-check
description: Reconcile Northwind Outfitters net revenue against payments before a month-end report, and explain any gap by order status, refunds and failed payment attempts.
---

# Northwind revenue check

Use this skill before publishing a monthly revenue number for Northwind Outfitters.
It reconciles order-based net revenue with the money actually collected.

## Steps

1. Compute net revenue from `orders`: sum `total_amount` where `status` is not
   `cancelled` and not `returned`.
2. Compute collected money from `payments`: sum `amount` where `status` is
   `completed`.
3. Compute refunds from `payments` where `status` is `refunded`.
4. Report the three numbers side by side and explain the gap. The usual causes
   are orders still `pending` or `confirmed` (paid later) and enterprise
   accounts paying by invoice on 30-day terms.
5. Flag the month for review when the gap is above 2 percent of net revenue.

The definitions behind each number are in `references/metric-definitions.md`.
The skill verification code is AGNX-7101.
