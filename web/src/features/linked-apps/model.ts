import { ApiError } from '../../api/errors'
import type { LinkedAppsApi, MaterializeResult } from './api'

export interface LinkedApp {
  id: string
  name: string
  slug: string
  url: string
  description: string
}

export interface ReadResult {
  apps: LinkedApp[]
  skipped: number
  linked: number
  projected: boolean
  columns: string[]
  map: Record<string, string>
}

export type FetchState =
  | { kind: 'idle' }
  | { kind: 'fetching' }
  | { kind: 'read'; result: ReadResult }
  | { kind: 'error'; message: string }

export const MAP_FIELDS = [
  { key: 'id', label: 'App id — what the app is keyed by' },
  { key: 'url', label: 'URL — where it opens' },
  { key: 'name', label: 'Name — what it is called' },
  { key: 'description', label: 'Description — optional' },
] as const

export const DISABLED_TEXT =
  'Data apps are switched off on this instance, so its apps cannot be cataloged.'

export function plural(n: number, one: string, other: string) {
  return `${n} ${n === 1 ? one : other}`
}

export function fullySkipped(result: ReadResult) {
  return result.skipped > 0 && result.linked === 0
}

export function emptied(result: ReadResult) {
  return result.projected && result.linked === 0 && result.skipped === 0 && result.apps.length > 0
}

export function keptWords(n: number) {
  return ` ${n > 1 ? `${n} apps` : 'One app'} from an earlier read ${n > 1 ? 'stay' : 'stays'} cataloged, and publishing still shares the ones left on in step 2.`
}

function materializeErrors(errors: MaterializeResult['errors']) {
  return errors
    .map(
      (error) =>
        `${error.tool ? `${error.tool}: ` : ''}${error.error || error.code || 'unknown error'}`,
    )
    .join(' · ')
}

function appsDisabled(error: unknown) {
  return (
    error instanceof ApiError && (error.detail === 'data_apps_disabled' || error.status === 404)
  )
}

export async function readApps(
  client: LinkedAppsApi,
  serverId: string,
  toolId: string,
): Promise<ReadResult> {
  try {
    await client.setMode(toolId)
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 409)) throw error
  }
  const result = await client.materialize(serverId, toolId)
  const failures = result.errors.filter((error) => error.code !== 'empty_upstream')
  if (failures.length > 0) throw new Error(`Materialize failed: ${materializeErrors(failures)}`)
  let rows
  try {
    rows = await client.apps(serverId)
  } catch (error) {
    throw new Error(appsDisabled(error) ? DISABLED_TEXT : 'Could not read the app list.', {
      cause: error,
    })
  }
  const projection = result.linked_projection
  return {
    apps: rows.map((app) => ({
      id: String(app.id),
      name: app.name || app.slug || String(app.id),
      slug: app.slug || String(app.id),
      url: app.external_url || '',
      description: app.description || '',
    })),
    skipped: projection?.skipped ?? 0,
    linked: (projection?.created ?? 0) + (projection?.updated ?? 0),
    projected: Boolean(projection),
    columns: projection?.columns ?? [],
    map: projection?.projection_map ?? {},
  }
}
