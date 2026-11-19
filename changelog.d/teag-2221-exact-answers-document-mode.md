### Added
- **Exact answers where SharePoint permissions are read per document.** With
  `graph.exact_answers` on, the new `graph.exact_answers_document_mode` switch
  (off by default) lets `POST /api/graph/aggregate`, `agnes graph aggregate`
  and the `graph_aggregate` tool answer while `sharepoint.read_model` is
  `document`, each number worked out over the claims whose files the caller can
  open. It answers only while `graph.visibility_mode` is `any_evidence`; under
  `all_evidence` the answer is still refused, because that check doesn't finish
  in time for a reader who can open most documents. A first answer about a large
  subject can run past 20 s before it is cached: it refuses with no number, never
  a partial one, and a retry answers. See
  [SharePoint](/documentation/admin-sharepoint).
