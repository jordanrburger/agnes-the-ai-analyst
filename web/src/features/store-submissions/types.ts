import type { components } from '../../api/schema'

export type StoreSubmissionAdminItem = components['schemas']['StoreSubmissionAdminItem']
export type StoreSubmissionsListResponse = components['schemas']['StoreSubmissionsListResponse']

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
