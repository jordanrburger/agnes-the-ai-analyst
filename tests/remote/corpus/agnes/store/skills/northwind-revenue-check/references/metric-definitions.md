# Metric definitions used by the revenue check

| Metric | Table | Rule |
|---|---|---|
| Net revenue | orders | `SUM(total_amount)` excluding `cancelled` and `returned` |
| Gross merchandise value | orders | `SUM(items_total)` excluding `cancelled` |
| Collected payments | payments | `SUM(amount)` where `status = 'completed'` |
| Refunded amount | payments | `SUM(amount)` where `status = 'refunded'` |

A failed payment attempt is followed by a second payment row for the same
order, so count distinct `order_id` values when you report payment success.
Reference AGNX-7102.
