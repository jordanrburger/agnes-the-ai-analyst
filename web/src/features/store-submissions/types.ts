import type { components } from '../../api/schema'

export type StoreSubmissionAdminItem = components['schemas']['StoreSubmissionAdminItem']
export type StoreSubmissionsListResponse = components['schemas']['StoreSubmissionsListResponse']

/** The 9 GET-form fields the legacy page reads
    (app/web/templates/admin_store_submissions.html), kept as one filter
    object so the route can hold them in URL search params like the rest of
    the queue's filters. `status` keeps the legacy comma-separated chip
    tokens (e.g. "blocked_inline,blocked_llm") rather than an array — it is
    passed straight through to the `?status=` query param either way. */
export interface SubmissionsFilters {
  status: string
  submitter: string
  type: string
  name: string
  version: string
  sort: string
  order: 'asc' | 'desc'
  limit: number
  skip: number
}

export const DEFAULT_FILTERS: SubmissionsFilters = {
  status: '',
  submitter: '',
  type: '',
  name: '',
  version: '',
  sort: 'created_at',
  order: 'desc',
  limit: 100,
  skip: 0,
}
