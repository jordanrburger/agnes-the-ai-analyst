/** `IssueQueueRow`'s shape — see `app/api/issues.py::IssueQueueRow`, the
    `response_model` `GET /api/admin/issues` carries. Every stored
    `issue_reports` column plus the joined `comment_count`; this list page
    reads only the handful the legacy table renders — see `ISSUE_COLUMNS`. */
export interface IssueQueueRow {
  id: string
  number: number
  title: string
  status: string
  created_by: string
  // Optional, not just nullable: a pydantic `Optional[x] = None` field
  // openapi generates as `key?: T | null` — absent and `null` both mean "no
  // value".
  created_by_email?: string | null
  external_key?: string | null
  external_category?: string | null
  external_error?: string | null
  last_activity_at: string
  created_at: string
}

/** The three fixed values the legacy `.fbar-seg` status tabs offer — `active`
    is a filter TOKEN ("not resolved"), never a stored status value. See
    `ExclusiveFacet` (`patterns/FacetFilter.tsx`). */
export type IssueQueueStatus = 'active' | 'resolved' | 'all'
