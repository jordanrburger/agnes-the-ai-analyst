import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import type { SourceConnection } from './types'
import { syncRecord } from './useSyncWatch'

export const CONFLUENCE_SYNC_FAILED =
  'Check that the service account can still read this space and its API token is valid, then sync again.'

export const confluenceEditHref = (id: string) =>
  `/admin/data-sources?source=${encodeURIComponent(id)}&confluence=${encodeURIComponent(id)}`

export function confluenceScopeLocked(connection: SourceConnection | undefined): boolean {
  const lastResult = syncRecord(connection).last_result
  return (
    connection?.has_secret === true ||
    Boolean(lastResult && (lastResult.added || lastResult.updated || lastResult.unchanged))
  )
}

export function confluenceErrorText(error: unknown): string {
  if (error instanceof ApiError && typeof error.detail === 'string') {
    const detail = error.detail
    if (detail === 'connection_name_exists') return 'A connection with this name already exists.'
    if (detail === 'confluence_service_requires_private_collection')
      return 'Choose a private, empty Collection you own. Create one or remove sharing grants from a Collection you own.'
    if (detail === 'confluence_service_scope_locked')
      return 'The scope of this connection is fixed. To index a different space, create another connection with its own Collection.'
    if (
      detail === 'document_source_collection_already_bound' ||
      detail === 'document_source_requires_dedicated_empty_collection'
    )
      return 'Choose an empty Collection that no other connection uses.'
    if (detail.startsWith('confluence_service_token_rejected:'))
      return detail.slice('confluence_service_token_rejected:'.length).trim()
  }
  return humanError(error)
}
