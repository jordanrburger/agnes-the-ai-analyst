import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { call } from '../people/api'
import { ADMIN_DIRECTORY_KEY, type DirectorySource } from './api'

export type DirectoryDifference = components['schemas']['DirectoryDifference']
export type DirectoryDifferences = components['schemas']['DirectoryDifferences']

export interface UnmatchedCandidate {
  user_id: string
  email: string
  name?: string | null
}

export interface UnmatchedPerson {
  person_id: string
  email: string
  name?: string | null
  source?: string | null
  reason?: string | null
  candidates?: UnmatchedCandidate[]
}

export interface UnmatchedList {
  data: UnmatchedPerson[]
  has_more?: boolean
  next_cursor?: string | null
}

export const differencesKey = [...ADMIN_DIRECTORY_KEY, 'differences'] as const
export const unmatchedKey = [...ADMIN_DIRECTORY_KEY, 'unmatched'] as const

const BASE = '/api/admin/directory'

export const differences = (): Promise<DirectoryDifferences> =>
  call('GET', `${BASE}/differences?limit=200`)

export const releaseEdit = (person: string, field: string): Promise<unknown> =>
  call('DELETE', `${BASE}/people/${encodeURIComponent(person)}/edits/${encodeURIComponent(field)}`)

export const moveSource = (source: string, rank: number): Promise<{ sources: DirectorySource[] }> =>
  call('PATCH', `${BASE}/sources/${encodeURIComponent(source)}`, { rank })

export async function unmatched(): Promise<UnmatchedList | null> {
  try {
    return await call<UnmatchedList>('GET', `${BASE}/unmatched?limit=200`)
  } catch (error) {
    if (error instanceof ApiError && [404, 405, 501].includes(error.status)) return null
    throw error
  }
}

export const linkPerson = (person: string, userId: string): Promise<unknown> =>
  call('POST', `${BASE}/people/${encodeURIComponent(person)}/link`, { user_id: userId })

export function valueText(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Empty'
  if (Array.isArray(value)) return value.join(' / ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
