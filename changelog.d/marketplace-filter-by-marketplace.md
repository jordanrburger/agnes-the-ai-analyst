### Added
- **Filter the Marketplace by the marketplace an item came from.** The Filter
  menu's new first category, *Marketplace*, lists every registered marketplace
  the reader reaches plugins from, by its display name and with a count, so an
  organization that keeps one marketplace per team or business domain can
  narrow the page to one or several of them. Offered only when plugins come
  from two or more marketplaces; the marketplace's name is searchable too.

### Fixed
- **A curated plugin's category is now a Tag.** `marketplace-metadata.json`
  documents `category` as a filter, but curated plugins never reached the Tags
  facet (only skills and plugins built in Agnes did). Their cards now carry the
  category tag and the Tags filter matches them.
