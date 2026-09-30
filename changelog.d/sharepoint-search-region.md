### Fixed
- **SharePoint document counts now work for tenants whose data lives outside
  North America.** The Graph Search call behind the completeness check's
  `expected` count and the site-split planner's folder balancing always sent
  `region: "NAM"`. Microsoft rejects that with a 400 for a tenant in any other
  region, and because a failed count reads as `0`, those tenants silently got
  `expected: 0` and split plans balanced on nothing (the crawl itself was
  unaffected). The region is now taken from Graph's own rejection, which names
  the valid one: the call is retried once with it, and the region is cached per
  tenant for the life of the process. A multi-geo tenant whose rejection lists
  several regions is searched in all of them and the counts summed. See
  `docs/sharepoint-extraction.md` →
  *Verifying completeness*.
