### Internal
- Built the React SPA twin of `/admin/marketplaces` (composed from the
  `IndexPage`/`SidePanel`/`ConfirmAction` patterns) and its `/_legacy` Jinja
  mirror. The route ships flagged off (`spa: false`) — the page still serves
  the existing server-rendered experience until a follow-up flips it on.
