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
export type OnlyInProviderPerson = components['schemas']['OnlyInProviderPerson']
export type DirectoryOnlyInProvider = components['schemas']['DirectoryOnlyInProvider']
export type ProviderNotice = components['schemas']['ProviderNotice']
export type DirectoryProviderNotices = components['schemas']['DirectoryProviderNotices']

export const differencesKey = [...ADMIN_DIRECTORY_KEY, 'differences'] as const
export const unmatchedKey = [...ADMIN_DIRECTORY_KEY, 'unmatched'] as const
export const departedKey = [...ADMIN_DIRECTORY_KEY, 'departed'] as const
export const onlyInProviderKey = [...ADMIN_DIRECTORY_KEY, 'only-in-provider'] as const
export const providerNoticesKey = [...ADMIN_DIRECTORY_KEY, 'provider-notices'] as const

const BASE = '/api/admin/directory'
const PAGE = 200

const personPath = (person: string) => `${BASE}/people/${encodeURIComponent(person)}`

export const releaseEdit = (person: string, field: string): Promise<unknown> =>
  call('DELETE', `${personPath(person)}/edits/${encodeURIComponent(field)}`)

export const moveSource = (source: string, rank: number): Promise<{ sources: DirectorySource[] }> =>
  call('PATCH', `${BASE}/sources/${encodeURIComponent(source)}`, { rank })

export type HeldField = 'unit' | 'manager_email' | 'title' | 'name'

export const holdEmpty = (
  source: string,
  fields: readonly HeldField[],
): Promise<{ sources: DirectorySource[] }> =>
  call('PATCH', `${BASE}/sources/${encodeURIComponent(source)}`, { held_empty: fields })

async function pages<T extends { data: unknown[]; has_more: boolean; next_cursor?: string | null }>(
  path: string,
): Promise<{ head: T; rows: T['data'] }> {
  const rows: T['data'] = []
  let head: T | undefined
  let cursor: string | null = null
  for (let page = 0; page < 25; page += 1) {
    const query: string = `limit=${PAGE}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
    const answer: T = await call<T>('GET', `${path}?${query}`)
    head ??= answer
    rows.push(...answer.data)
    if (!answer.has_more || !answer.next_cursor) break
    cursor = answer.next_cursor
  }
  return { head: head as T, rows }
}

async function everyPage<
  T extends { data: unknown[]; has_more: boolean; next_cursor?: string | null },
>(path: string): Promise<T['data']> {
  return (await pages<T>(path)).rows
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

export async function onlyInProvider(): Promise<{
  mainSource: string | null
  rows: OnlyInProviderPerson[]
}> {
  const { head, rows } = await pages<DirectoryOnlyInProvider>(`${BASE}/only-in-provider`)
  return { mainSource: head.main_source, rows: rows as OnlyInProviderPerson[] }
}

export const providerNotices = (): Promise<ProviderNotice[]> =>
  everyPage<DirectoryProviderNotices>(`${BASE}/provider-notices`) as Promise<ProviderNotice[]>

export const includePerson = (person: string): Promise<unknown> =>
  call('PATCH', personPath(person), { included: true })

export const ignorePerson = (person: string): Promise<unknown> =>
  call('PATCH', personPath(person), { ignored: true })

export const markLeft = (person: string): Promise<unknown> =>
  call('PATCH', personPath(person), { left: true })
