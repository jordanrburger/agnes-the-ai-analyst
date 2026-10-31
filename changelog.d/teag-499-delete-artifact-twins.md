### Internal
- The Jinja twins of `/artifacts/{id}` and `/artifacts/{id}/ask` are gone:
  their `/_legacy` routes, the Jinja handlers behind the React pages,
  `artifact_detail.html`, `artifact_ask.html`, the partials and the
  `macros/_detail.html` scaffold only they used, and the page-only scripts
  and stylesheets. The route records say `"legacy": false`.
