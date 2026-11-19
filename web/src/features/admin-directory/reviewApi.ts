import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { call } from '../people/api'
import { ADMIN_DIRECTORY_KEY, type DirectorySource } from './api'

export type DirectoryDifference = components['schemas']['DirectoryDifference']
export type DirectoryDifferences = components['schemas']['DirectoryDifferences']
export type UnmatchedRecord = components['schemas']['UnmatchedRecord']
export type UnmatchedCandidate = components['schemas']['UnmatchedCandidate']
export type DirectoryUnmatched = components['schemas']['DirectoryUnmatched']
export type DepartedPerson = components['schemas']['DepartedPerson']
export type DirectoryDeparted = components['schemas']['DirectoryDeparted']
export type DirectoryPersonOut = components['schemas']['DirectoryPersonOut']

export const differencesKey = [...ADMIN_DIRECTORY_KEY, 'differences'] as const
export const unmatchedKey = [...ADMIN_DIRECTORY_KEY, 'unmatched'] as const
export const departedKey = [...ADMIN_DIRECTORY_KEY, 'departed'] as const

const BASE = '/api/admin/directory'
const PAGE = 200

const personPath = (person: string) => `${BASE}/people/${encodeURIComponent(person)}`

export const releaseEdit = (person: string, field: string): Promise<unknown> =>
  call('DELETE', `${personPath(person)}/edits/${encodeURIComponent(field)}`)

export const moveSource = (source: string, rank: number): Promise<{ sources: DirectorySource[] }> =>
  call('PATCH', `${BASE}/sources/${encodeURIComponent(source)}`, { rank })

async function everyPage<
  T extends { data: unknown[]; has_more: boolean; next_cursor?: string | null },
>(path: string): Promise<T['data']> {
  const rows: T['data'] = []
  let cursor: string | null = null
  for (let page = 0; page < 25; page += 1) {
    const query: string = `limit=${PAGE}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
    const answer: T = await call<T>('GET', `${path}?${query}`)
    rows.push(...answer.data)
    if (!answer.has_more || !answer.next_cursor) break
    cursor = answer.next_cursor
  }
  return rows
}

export async function unmatched(): Promise<UnmatchedRecord[] | null> {
  try {
    return (await everyPage<DirectoryUnmatched>(`${BASE}/unmatched`)) as UnmatchedRecord[]
  } catch (error) {
    if (error instanceof ApiError && [404, 405, 501].includes(error.status)) return null
    throw error
  }
}

export const differences = (): Promise<DirectoryDifference[]> =>
  everyPage<DirectoryDifferences>(`${BASE}/differences`) as Promise<DirectoryDifference[]>

export const departed = (): Promise<DepartedPerson[]> =>
  everyPage<DirectoryDeparted>(`${BASE}/departed`) as Promise<DepartedPerson[]>

export const personRecord = (person: string): Promise<DirectoryPersonOut> =>
  call('GET', personPath(person))

export const linkRecord = (person: string, unmatchedId: string): Promise<DirectoryPersonOut> =>
  call('POST', `${personPath(person)}/link`, { unmatched_id: unmatchedId })

export const unlinkRecord = (person: string, unmatchedId: string): Promise<DirectoryPersonOut> =>
  call('DELETE', `${personPath(person)}/link?unmatched_id=${encodeURIComponent(unmatchedId)}`)

export const linkAccount = (person: string, userId: string): Promise<DirectoryPersonOut> =>
  call('POST', `${personPath(person)}/link`, { user_id: userId })

export const unlinkAccount = (person: string): Promise<DirectoryPersonOut> =>
  call('DELETE', `${personPath(person)}/link`)

export const addAlias = (person: string, email: string): Promise<DirectoryPersonOut> =>
  call('POST', `${personPath(person)}/aliases`, { email })

export const removeAlias = (person: string, email: string): Promise<DirectoryPersonOut> =>
  call('DELETE', `${personPath(person)}/aliases/${encodeURIComponent(email)}`)

export function valueText(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Empty'
  if (Array.isArray(value)) return value.join(' / ')
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}
