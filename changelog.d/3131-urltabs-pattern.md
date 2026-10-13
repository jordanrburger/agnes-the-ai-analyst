### Internal

- Web: new `UrlTabs` pattern (in-page tabs chosen by `?tab=` or `#hash`) and a `tabs` prop on `FormPage`; the staged React head of `/admin/prompts` gains a Template repository tab.

### Fixed

- Admin prompts: syncing the template repository now lists the template check errors instead of reporting a plain success when the template does not render.
