import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import type { StatusTone } from '../../patterns'
import { relativeAgo } from '../../patterns/moment'
import type { AdminDataSourcesClient } from './api'
import type { CollectionSyncCell, SourceConnection } from './types'

export const GD_SOURCE_TYPE = 'google_drive'
export const NEW_COLLECTION = '__new__'
export const DEFAULT_SCHEDULE = 'every 6h'
export const driveEditHref = (id: string) =>
  `/admin/data-sources?source=${encodeURIComponent(id)}&drive=${encodeURIComponent(id)}`
export const DEPENDENCY_MISSING_TEXT =
  'This server does not include the Google API client packages Google Drive needs. Ask whoever runs it to install agnes[server] or to use an image that includes it, then try again.'
export const SYNC_FAILED_TEXT =
  'The sync could not finish. Check that the folder is still shared with the service account and that its key is still valid, then sync again.'
export const SYNC_WATCH_MS = 5000
export const SYNC_WATCH_LIMIT_MS = 180000

const MIN_FOLDER_ID_LENGTH = 10
const FOLDER_ID = /^[A-Za-z0-9_-]+$/
const FOLDER_IN_PATH = /\/folders\/([A-Za-z0-9_-]+)/
const DRIVE_HOSTS = new Set(['drive.google.com', 'docs.google.com'])

export const SCHEDULE_PRESETS = [
  { value: 'every 1h', label: 'Every hour' },
  { value: DEFAULT_SCHEDULE, label: 'Every 6 hours' },
  { value: 'daily 03:00', label: 'Every day at 03:00 UTC' },
  { value: 'manual', label: 'Only when I start it' },
] as const

export interface DriveForm {
  name: string
  folder: string
  recursive: boolean
  key: string
  collection: string
  newCollection: string
  schedule: string
}

export const EMPTY_DRIVE_FORM: DriveForm = {
  name: '',
  folder: '',
  recursive: false,
  key: '',
  collection: '',
  newCollection: '',
  schedule: DEFAULT_SCHEDULE,
}

export function driveFolderId(input: string): string | null {
  const text = input.trim()
  if (text === '') return null
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(text) && !text.includes('/')) {
    return FOLDER_ID.test(text) && text.length >= MIN_FOLDER_ID_LENGTH ? text : null
  }
  let url: URL
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`)
  } catch {
    return null
  }
  if (!DRIVE_HOSTS.has(url.hostname)) return null
  const found = FOLDER_IN_PATH.exec(url.pathname)?.[1] ?? url.searchParams.get('id')
  return found && FOLDER_ID.test(found) && found.length >= MIN_FOLDER_ID_LENGTH ? found : null
}

export interface ServiceAccountKey {
  email: string
}

export function readServiceAccountKey(text: string): ServiceAccountKey | string {
  let info: unknown
  try {
    info = JSON.parse(text)
  } catch {
    return 'That is not valid JSON. Open the key file you downloaded from Google Cloud and paste all of it.'
  }
  const key = info as { type?: unknown; client_email?: unknown; private_key?: unknown }
  if (!key || typeof key !== 'object' || key.type !== 'service_account')
    return 'That is not a service account key. In Google Cloud, create a key for the service account in JSON format.'
  if (typeof key.client_email !== 'string' || !key.client_email.includes('@'))
    return 'The key has no service account email, so it looks incomplete. Download it again and paste all of it.'
  if (typeof key.private_key !== 'string' || key.private_key.trim() === '')
    return 'The key has no private key part, so it looks incomplete. Download it again and paste all of it.'
  return { email: key.client_email }
}

export function keyEmail(text: string): string | null {
  const key = readServiceAccountKey(text)
  return typeof key === 'string' ? null : key.email
}

export function checkConnectStep(form: DriveForm, hasKey: boolean): string | null {
  if (!form.name.trim()) return 'Name the connection.'
  if (driveFolderId(form.folder) === null)
    return 'Paste the link of the Drive folder (the one you copy from the browser address bar), or its id.'
  if (form.key.trim() === '') {
    return hasKey ? null : 'Paste the service account key.'
  }
  const key = readServiceAccountKey(form.key.trim())
  return typeof key === 'string' ? key : null
}

export function checkDestinationStep(form: DriveForm): string | null {
  if (!form.collection) return 'Pick the Collection that receives the documents, or create one.'
  if (form.collection === NEW_COLLECTION && !form.newCollection.trim())
    return 'Name the new Collection.'
  return null
}

export function driveConfig(form: DriveForm, collectionId: string) {
  return {
    folder_id: driveFolderId(form.folder) ?? '',
    collection_id: collectionId,
    recursive: form.recursive,
    schedule: form.schedule,
  }
}

export function driveFormFrom(connection: SourceConnection): DriveForm {
  const config =
    connection.config && typeof connection.config === 'object'
      ? (connection.config as Record<string, unknown>)
      : {}
  const text = (value: unknown, fallback: string) =>
    typeof value === 'string' && value !== '' ? value : fallback
  return {
    ...EMPTY_DRIVE_FORM,
    name: connection.name,
    folder: text(config.folder_id, ''),
    recursive: config.recursive === true,
    collection: text(config.collection_id, ''),
    schedule: text(config.schedule, DEFAULT_SCHEDULE),
  }
}

const HOURS = /^every (\d+)h$/i
const MINUTES = /^every (\d+)m$/i
const DAILY = /^daily (\d{1,2}:\d{2}(?:\s*,\s*\d{1,2}:\d{2})*)$/i

export function scheduleLabel(schedule: string): string {
  const text = schedule.trim()
  const preset = SCHEDULE_PRESETS.find((p) => p.value === text.toLowerCase())
  if (preset) return preset.label
  const hours = HOURS.exec(text)?.[1]
  if (hours !== undefined) return Number(hours) === 1 ? 'Every hour' : `Every ${hours} hours`
  const minutes = MINUTES.exec(text)?.[1]
  if (minutes !== undefined) return `Every ${minutes} minutes`
  const daily = DAILY.exec(text)?.[1]
  if (daily) return `Every day at ${daily.replace(/\s*,\s*/g, ', ')} UTC`
  return 'Custom schedule'
}

export function scheduleOptions(current: string): { value: string; label: string }[] {
  const options: { value: string; label: string }[] = SCHEDULE_PRESETS.map((p) => ({ ...p }))
  if (!options.some((o) => o.value === current))
    options.push({ value: current, label: scheduleLabel(current) })
  return options
}

export function resultText(result: NonNullable<CollectionSyncCell['last_result']>): string {
  const parts = [
    `${result.added} added`,
    `${result.updated} updated`,
    `${result.unchanged} unchanged`,
    `${result.deleted} removed`,
  ]
  if (result.failed_count > 0) parts.push(`${result.failed_count} failed`)
  return parts.join(' · ')
}

export function driveStatus(cell: CollectionSyncCell | null | undefined): {
  tone: StatusTone
  reason: string
} | null {
  if (!cell) return null
  if (cell.deletion_refused) return { tone: 'needs-you', reason: 'Sync stopped' }
  if (cell.last_error) return { tone: 'failed', reason: 'Last sync failed' }
  if (!cell.last_run_at) return { tone: 'scheduled', reason: 'Not synced yet' }
  return { tone: 'ready', reason: `Synced ${relativeAgo(cell.last_run_at)}` }
}

export function driveErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (
      detail &&
      typeof detail === 'object' &&
      (detail as { error?: unknown }).error === 'google_drive_dependencies_missing'
    )
      return DEPENDENCY_MISSING_TEXT
    const text = typeof detail === 'string' ? detail : ''
    if (text.startsWith('google_drive_key_invalid:'))
      return `The key was not accepted: ${text.slice('google_drive_key_invalid:'.length).trim()}. Go back, paste a correct key and try again.`
    if (text.startsWith('google_drive_key_rejected:'))
      return text.slice('google_drive_key_rejected:'.length).trim()
    if (text === 'connection_name_exists')
      return 'A connection with this name already exists. Go back and pick another name.'
    if (text === 'document_source_collection_already_bound')
      return 'This Collection is unavailable for this connection. Choose another Collection or create a new one.'
    if (error.status === 501)
      return 'Google Drive folders need the Postgres database, which this instance does not use.'
  }
  return humanError(error)
}

export interface DriveSetup {
  connectionId: string
  collection: {
    id: string
    name: string
    slug: string
    created: boolean
    visibility: string | null
  }
  detail: string
  jobId: string | null
  syncError: string | null
}

export interface DriveProgress {
  connectionId: string | null
  collection: DriveSetup['collection'] | null
  keyStored: boolean
}

export const NO_PROGRESS: DriveProgress = { connectionId: null, collection: null, keyStored: false }

export async function saveDriveConnection(
  client: AdminDataSourcesClient,
  form: DriveForm,
  progress: DriveProgress,
  editId: string | null,
  onProgress: (next: DriveProgress) => void,
): Promise<{ connectionId: string; collection: NonNullable<DriveProgress['collection']> }> {
  let state = progress
  const remember = (patch: Partial<DriveProgress>) => {
    state = { ...state, ...patch }
    onProgress(state)
  }
  let collection = state.collection
  if (form.collection === NEW_COLLECTION) {
    const name = form.newCollection.trim()
    if (!collection || !collection.created || collection.name !== name) {
      const made = await client.createCollection(name)
      collection = {
        id: made.id,
        name: made.name,
        slug: made.slug,
        created: true,
        visibility: made.visibility ?? null,
      }
      remember({ collection })
    }
  } else {
    const rows = await client.collections()
    const row = rows.find((c) => c.id === form.collection)
    if (!row) throw new Error('That Collection no longer exists. Go back and pick another one.')
    collection = { id: row.id, name: row.name, slug: row.slug, created: false, visibility: null }
    remember({ collection })
  }
  const config = driveConfig(form, collection.id)
  const id = state.connectionId ?? editId
  const saved = id
    ? await client.updateConnection(id, { name: form.name.trim(), config })
    : await client.createCollectionSyncConnection('google_drive', form.name.trim(), config)
  remember({ connectionId: saved.id })
  return { connectionId: saved.id, collection }
}
