### Internal
- The widget-island layer for Jinja pages is gone: seven unused islands are
  deleted, the deck preview pane and the agent avatar painter are plain SPA
  modules, Ask anywhere loads from the React root instead of a template tag,
  and `ISLAND_ENTRIES` / `spa_island_tags` are removed. The reader-host Space
  map keeps its own Vite entry, now under `web/src/reader/`.
