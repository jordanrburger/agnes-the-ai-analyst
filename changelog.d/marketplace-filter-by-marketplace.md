### Added
- **Filter the Marketplace by the marketplace an item came from.** The Filter
  menu's new first category, *Marketplace*, lists every registered marketplace
  the reader reaches plugins from, by display name and with a count, so an
  organization that keeps one marketplace per team or business domain can
  narrow the page to one or several of them. The choice is kept in the URL
  (`?marketplace=a,b`), so a team can share a link to its own shelf; a stale
  value in a link is dropped rather than emptying the page. Offered only when
  plugins come from two or more marketplaces; on an instance without the named
  browse destinations, the single Library page offers it too, after Tags. Each plugin card's meta line now
  names its marketplace ("Plugin · Marketing"), and the marketplace bundled
  with every instance is named after the instance ("From <instance name>")
  and sorts last.

### Fixed
- **A curated plugin's category is now a Tag.** `marketplace-metadata.json`
  documents `category` as a filter, but curated plugins never reached the Tags
  facet (only skills and plugins built in Agnes did). Their cards now carry the
  category as a tag pill, and the Tags filter matches them.
- **Searching inside a long Filter-menu category no longer brings back dead
  options.** A category with more than ten options has a search field; typing
  in it and clearing it used to re-show every option the page had withdrawn
  because it would match nothing under the current search, so a click on one
  led to an empty list. The field now marks its own misses separately.
