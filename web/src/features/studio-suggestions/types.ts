/** `AuthoringSuggestionsRepository._row_to_dict`'s shape — see
    `app/api/authoring_suggestions.py::AuthoringSuggestion`, the `response_model`
    this type mirrors. `payload` is a domain-defined create body
    (data-package / mcp / marketplace / corporate-memory / semantic-layer),
    never a fixed shape — the moderation queue renders it as opaque JSON. */
export interface AuthoringSuggestion {
  id: string
  domain: string
  payload: Record<string, unknown>
  status: string
  // Optional, not just nullable: a pydantic `Optional[x] = None` field openapi
  // generates as `key?: T | null` — absent and `null` both mean "no value".
  created_by?: string | null
  created_at?: string | null
  resolved_at?: string | null
  resolved_by?: string | null
  resolution_note?: string | null
  created_resource_id?: string | null
}

/** `approve_suggestion`/`reject_suggestion`'s shared return shape. */
export interface ResolveResult {
  id: string
  status: string
  created_resource_id?: string | null
}

/** `run_mining`'s return shape — reported in the "Run memory mining" toast. */
export interface MiningRunResult {
  created: string[]
  skipped_pii: number
  skipped_existing: number
  authors: number
}

/** The three fixed values the legacy `.sug-tab` toolbar offers — always
    exactly one selected, never cleared. See `ExclusiveFacet` (`patterns/facets.ts`). */
export type SuggestionStatus = 'pending' | 'approved' | 'rejected'
