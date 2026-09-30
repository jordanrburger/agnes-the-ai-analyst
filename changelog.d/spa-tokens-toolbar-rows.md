### Internal
- The React `/admin/tokens` page (still `spa: false`) puts its count tiles on
  their own row above the search and sort, as the Jinja page does, instead of
  squeezing the search to a sliver; the `IndexPage` toolbar now wraps at every
  width and keeps its search at least 200px wide.
