### Added
- **Browse the Marketplace by the marketplace an item came from.** Under the
  Verified/Community tabs a row of buttons, "All" plus one per registered
  marketplace with a live count, narrows the page to one or several
  marketplaces in a click. An organization that keeps one marketplace per team
  or business domain can browse by domain this way. The choice is in the URL
  (`?marketplace=a,b`), so a team can share a link to its own shelf. The row
  appears only when plugins come from two or more marketplaces, hides on a tab
  with nothing from any marketplace, and drops a stale value in a link instead
  of emptying the page. Each plugin card's meta line now names its marketplace
  ("Plugin · Marketing"), and the marketplace Agnes bundles with every
  instance reads "From Agnes" and sorts last.

### Fixed
- **A curated plugin's category is now a Tag.** `marketplace-metadata.json`
  documents `category` as a filter, but curated plugins never reached the Tags
  facet (only skills and plugins built in Agnes did). Their cards now carry the
  category as a tag pill, and the Tags filter matches them.

### Internal
- `FilterToolbar`'s `control` option may now match several buttons, each
  naming its value in `data-facet-value`, and the engine exposes
  `clearFacet(key)`. A single toggle button, as before, is the one-button case.
