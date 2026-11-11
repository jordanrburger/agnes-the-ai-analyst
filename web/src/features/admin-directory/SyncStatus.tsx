import { Button } from '@keboola/design'
import { useMutation, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import {
  IndexSection,
  SourceCard,
  Timestamp,
  type NoteItem,
  type SourceCardProps,
  type StripFact,
} from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { sourcesKey } from './api'
import { DIRECTORY_SYNC_KEY, runDirectorySync } from './syncApi'
import {
  SYNC_RUN_LIMIT,
  settingsHref,
  type DirectorySyncProvider,
  type DirectorySyncProviderKey,
  type DirectorySyncRunResult,
  type DirectorySyncStatus,
} from './syncModel'

const DESCRIPTION =
  'Manager, title and unit read from your identity provider; an import or an admin edit wins.'

function grantText(row: DirectorySyncProvider): string {
  return `Grant ${row.missing_scope ?? 'the read permission'}`
}

function pipeline(row: DirectorySyncProvider): StripFact[] {
  const { counts } = row
  return [
    { label: 'People', value: formatNumber(counts.people) },
    { label: 'Filled', value: formatNumber(counts.filled) },
    { label: 'Only here', value: formatNumber(counts.owned) },
    {
      label: 'Shadowed',
      value: formatNumber(counts.shadowed),
      hint: 'An import or an admin edit has another value',
    },
    ...(counts.stale > 0 ? [{ label: 'Stale', value: formatNumber(counts.stale) }] : []),
    {
      label: 'Last read',
      value: row.last_run_at ? <Timestamp value={row.last_run_at} /> : "Hasn't run yet",
    },
  ]
}

export function syncCardProps(row: DirectorySyncProvider): SourceCardProps {
  const href = settingsHref(row.provider)
  const missing = row.scope === 'missing'
  return {
    name: row.label,
    href,
    kind: 'Directory sync',
    logo: { seed: row.provider },
    ...(missing
      ? { status: 'needs-you' as const, reason: grantText(row) }
      : row.last_error
        ? { status: 'failed' as const, reason: row.hint ?? 'The last read failed.' }
        : {}),
    pipeline: pipeline(row),
    ...(missing
      ? {
          next: {
            text: row.hint ?? `${grantText(row)} in ${row.label}, then sync again.`,
            cta: 'Open settings',
            href,
          },
        }
      : {}),
  }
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

export function DirectorySyncSection({
  query,
}: {
  query: UseQueryResult<DirectorySyncStatus | null>
}) {
  const queryClient = useQueryClient()
  const sync = useMutation({
    mutationFn: (row: DirectorySyncProvider) =>
      runDirectorySync({ provider: row.provider, limit: SYNC_RUN_LIMIT }),
    onSuccess: (result, row) => {
      const text = runSummary(row.label, result)
      const refused = result.providers[0]?.missing_scope
      if (refused) toast.warning(text)
      else toast.success(text)
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: DIRECTORY_SYNC_KEY })
      void queryClient.invalidateQueries({ queryKey: sourcesKey })
    },
  })
  if (query.isPending || query.data === null) return null
  const configured = (query.data?.providers ?? []).filter((row) => row.configured)
  if (!query.isError && configured.length === 0) return null
  const running = (provider: DirectorySyncProviderKey) =>
    sync.isPending && sync.variables?.provider === provider
  return (
    <IndexSection
      anchorId="directory-sync"
      title="Directory sync"
      meta={DESCRIPTION}
      query={{
        data: configured,
        isPending: false,
        isError: query.isError,
        error: query.error,
        refetch: query.refetch,
      }}
      body={{
        columns: [],
        rowKey: (row) => row.provider,
        view: 'cards',
        card: (row) => <SourceCard {...syncCardProps(row)} />,
        rowActions: {
          quick: (row) => (
            <Button
              variant="secondary"
              size="small"
              disabled={sync.isPending}
              onClick={() => sync.mutate(row)}
            >
              {running(row.provider) ? 'Syncing…' : 'Sync now'}
            </Button>
          ),
          label: (row) => `Actions for ${row.label}`,
        },
        messages: {
          loading: 'Loading directory sync…',
          empty: '',
          failed: 'Directory sync status did not load.',
        },
      }}
    />
  )
}
