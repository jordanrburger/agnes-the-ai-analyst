# /admin/tables feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja head
(`where-filters-builder.js`, removed in 8e86f26be8). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] Visual where-filter builder on register and edit: rows of column · operator (= ≠ > ≥ < ≤) · comma-separated values with ×, "+ Add filter", an optional date range (column, from, to → `ge`/`le`), and "Edit raw JSON"; a value with a comma (or JSON that is not a list of filters) opens the raw editor — `WhereFiltersBuilder.attach`, `serializeFilterRows`, `dateRangeRows` (React: `WhereFiltersEditor` over `whereFilters.ts`; the edit form's field is `FormPage` `kind: 'custom'`; audit row U2)
