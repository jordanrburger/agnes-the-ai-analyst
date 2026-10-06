---
name: order-audit
description: Audit Northwind Outfitters orders for data quality problems such as totals that do not add up, orphan order lines and payments without an order.
---

# Order audit

Run these checks against the Northwind Outfitters commerce tables and report
every failing row count:

1. `orders.total_amount` must equal `items_total - discount_amount + shipping_amount`
   within one cent.
2. Every `order_items.order_id` must exist in `orders`.
3. Every `payments.order_id` must exist in `orders`.
4. A `returned` order must have exactly one `refunded` payment.

Report the result as a short table with the check, the failing row count and
one example id. The audit reference code is AGNX-7301.
