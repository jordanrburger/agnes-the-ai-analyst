import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { NoteItem } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { sourcesKey } from './api'
import { DIRECTORY_SYNC_KEY, runDirectorySync } from './syncApi'
import {
  SYNC_RUN_LIMIT,
  settingsHref,
  type DirectorySyncProvider,
  type DirectorySyncRunResult,
  type DirectorySyncStatus,
} from './syncModel'

function grantText(row: DirectorySyncProvider): string {
  return `Grant ${row.missing_scope ?? 'the read permission'}`
}

export function directorySyncNoticeItems(
  status: DirectorySyncStatus | null | undefined,
): NoteItem[] {
  return (status?.providers ?? [])
    .filter((row) => row.configured && row.scope === 'missing')
    .map((row) => ({
      id: `adm-dir-sync-${row.provider}`,
      tone: 'warn',
      title: `Directory sync can't read from ${row.label}`,
      detail: row.hint ?? `${grantText(row)} in ${row.label}.`,
      action: { label: 'Open settings', href: settingsHref(row.provider) },
    }))
}

export function runSummary(label: string, result: DirectorySyncRunResult): string {
  const row = result.providers[0]
  if (!row || row.skipped) return `${label} isn't connected, so nothing was read.`
  if (row.missing_scope) return `${label} refused the read. Grant ${row.missing_scope}.`
  const parts = [
    `Read ${pluralize(row.read, 'person', 'people')}, ${formatNumber(row.updated)} updated.`,
  ]
  if (row.failed > 0) parts.push(`${pluralize(row.failed, 'person', 'people')} could not be read.`)
  if (row.remaining > 0 || result.timed_out)
    parts.push(`${formatNumber(row.remaining)} left, sync again to continue.`)
  return parts.join(' ')
}

export function useSyncNow(status: DirectorySyncStatus | null | undefined) {
  const queryClient = useQueryClient()
  const configured = (status?.providers ?? []).filter((row) => row.configured)
  const sync = useMutation({
    mutationFn: async () => {
      const results: { row: DirectorySyncProvider; result: DirectorySyncRunResult }[] = []
      for (const row of configured)
        results.push({
          row,
          result: await runDirectorySync({ provider: row.provider, limit: SYNC_RUN_LIMIT }),
        })
      return results
    },
    meta: { success: { inPlace: true } },
    onSuccess: (results) => {
      for (const { row, result } of results) {
        const text = runSummary(row.label, result)
        if (result.providers[0]?.missing_scope) toast.warning(text)
        else toast.success(text)
      }
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: DIRECTORY_SYNC_KEY })
      void queryClient.invalidateQueries({ queryKey: sourcesKey })
    },
  })
  return { available: configured.length > 0, sync }
}
