import type { ReactNode } from 'react'
import { Timestamp } from '../../patterns'
import type { JobRecord } from './types'

interface SyncResultPayload {
  synced_tables?: unknown
  skipped_unchanged?: unknown
  errors?: unknown
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

export function runSummaryContent(job: JobRecord): ReactNode | null {
  const result = job.payload?.result as SyncResultPayload | undefined
  if (!result) return null
  const refreshed = asArray(result.synced_tables).length
  const skipped = asArray(result.skipped_unchanged) as { table?: string }[]
  const failed = asArray(result.errors).length
  const skippedNames = skipped
    .map((s) => s.table)
    .filter((n): n is string => !!n)
    .join(', ')
  return (
    <>
      Last run: <strong>{refreshed}</strong> refreshed
      {skipped.length > 0 && (
        <>
          {' · '}
          <strong>{skipped.length}</strong> unchanged upstream, skipped{' '}
          <span title={skippedNames}>({skippedNames})</span>
        </>
      )}
      {failed > 0 && (
        <>
          {' · '}
          <strong>{failed}</strong> failed
        </>
      )}
      {job.finished_at && (
        <>
          {' · '}
          <Timestamp value={job.finished_at} />
        </>
      )}
    </>
  )
}
