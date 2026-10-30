### Internal
- The Jinja twins of `/library/{slug}` and `/library/{slug}/f/{file_id}` are
  gone: their `/_legacy` routes, the Jinja handlers behind the React pages,
  the `/library/{slug}/facts` and `/library/{slug}/f/{file_id}/facts`
  fragments, `library_detail.html`, `library_file_detail.html`, their graph
  section templates, `js/file_preview.js`, `css/file_preview.css`,
  `js/library_content_search.js` and `js/library_graph_section.js`. Both
  route records say `"legacy": false`.
- The old Library index's `/library/{slug}/peek` and
  `/library/{slug}/matching-files` HTML fragments are gone too, with
  `library_matching_file_rows.html` and `macros/_library_row.html`; the React
  Library reads `GET /api/library/folders/{collection_id}/files`.
