### Changed
- **`/admin/data-packages` and its detail page now render real
  `@keboola/design` components inside their React archetypes**, not just
  Agnes's legacy CSS vocabulary: buttons, the search input, the data table's
  body cells and the loading/empty/error state panel are DS components. A
  route composed from `IndexPage`/`DetailPage` picks up the design system
  automatically; no route or feature code changed. Table header cells,
  `Note`'s action link, `FacetFilter`, `PageHeader` and the confirm dialog
  stay on legacy markup — see `docs/frontend-spa.md` → *Design-system
  components inside archetypes* for why.
