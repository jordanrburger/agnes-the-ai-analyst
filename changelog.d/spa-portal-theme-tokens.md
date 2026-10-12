### Fixed
- **Menus, popovers, selects and tooltips on React pages now follow dark mode
  and the instance's brand.** These layers open outside the page's own
  container, so they fell back to the design system's stock light palette:
  white boxes on a dark page, and the stock blue instead of the brand colour in
  light mode. The SPA's brand tokens now reach every design-system layer
  wherever it opens, without touching the server-rendered chrome.
