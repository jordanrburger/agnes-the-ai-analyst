import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { DeleteAppDialog } from '../../features/admin-apps/DeleteAppDialog'
import { CleanupDialog } from '../../features/admin-apps/CleanupDialog'
import { TransferDialog } from '../../features/admin-apps/TransferDialog'
import {
  APPS_KEY,
  WINDOWS,
  adminAppsApi,
  appsKey,
  readableError,
  type AdminAppRow,
  type GcResult,
  type TransferResult,
} from '../../features/admin-apps/api'
import { COLUMNS, ORDERINGS, searchText, stateWord } from '../../features/admin-apps/model'
import { IndexPage, ResultDialog, type FacetSelection } from '../../patterns'
import { Segmented } from '../../patterns/Segmented'
import { toast } from '../../patterns/toast'

interface AppsSearch {
  q?: string
  state?: string
  owner?: string
  sort?: string
  days?: string
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): AppsSearch {
  const sort = text(raw.sort)
  const days = text(raw.days)
  return {
    ...(days && days !== '30' && WINDOWS.some((w) => w.id === days) && { days }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(text(raw.state) && { state: text(raw.state) }),
    ...(text(raw.owner) && { owner: text(raw.owner) }),
    ...(sort && ORDERINGS.some((o) => o.id === sort) && sort !== 'idle' && { sort }),
  }
}

function split(value: string | undefined): string[] {
  return value ? value.split(',').filter(Boolean) : []
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

export const Route = createFileRoute('/admin/apps')({
  validateSearch,
  component: AdminAppsRoute,
})

function AdminAppsRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const client = useMemo(() => adminAppsApi(api), [api])
  const queryClient = useQueryClient()
  const days = search.days ?? '30'
  const apps = useQuery({ queryKey: appsKey(days), queryFn: () => client.list(days) })
  const [transferring, setTransferring] = useState<AdminAppRow | null>(null)
  const [deleting, setDeleting] = useState<AdminAppRow | null>(null)
  const [cleaning, setCleaning] = useState(false)
  const [transferred, setTransferred] = useState<TransferResult | null>(null)
  const [cleaned, setCleaned] = useState<GcResult | null>(null)

  const refresh = () => queryClient.invalidateQueries({ queryKey: APPS_KEY })
  const update = (patch: Partial<AppsSearch>) =>
    void navigate({
      resetScroll: false,
      replace: true,
      search: (prev: AppsSearch) => ({ ...prev, ...patch }),
    })

  const remove = useMutation({
    mutationFn: ({ app, deleteTables }: { app: AdminAppRow; deleteTables: boolean }) =>
      client.remove(app.slug, deleteTables),
    onSuccess: (_result, { app, deleteTables }) => {
      toast.success(
        app.tables > 0
          ? `Deleted ${app.name}; ${deleteTables ? 'its tables were deleted too' : 'its tables were kept'}`
          : `Deleted ${app.name}`,
      )
      setDeleting(null)
      return refresh()
    },
    onError: (error: ApiError) => toast.error('Delete failed: ' + readableError(error)),
  })

  const selection: FacetSelection = {
    state: split(search.state),
    owner: split(search.owner),
  }

  return (
    <IndexPage<AdminAppRow>
      header={{
        title: 'Apps',
        subtitle: 'Every app on this instance, whoever owns it.',
      }}
      views={
        <Segmented
          type="single"
          size="small"
          aria-label="Usage period"
          value={days}
          onValueChange={(next: string) => next && update({ days: next === '30' ? undefined : next })}
        >
          {WINDOWS.map((w) => (
            <Segmented.Item key={w.id} value={w.id}>
              {w.label}
            </Segmented.Item>
          ))}
        </Segmented>
      }
      primaryAction={{ label: 'Remove unused apps', onClick: () => setCleaning(true) }}
      search={{
        label: 'Search apps',
        placeholder: 'Search names, slugs and owners',
        value: search.q ?? '',
        onChange: (next) => update({ q: next.trim() === '' ? undefined : next }),
        searchText,
      }}
      facets={{
        label: 'Filter apps',
        noun: 'app',
        list: [
          { key: 'state', label: 'State', values: (row: AdminAppRow) => [stateWord(row)] },
          { key: 'owner', label: 'Owner', values: (row: AdminAppRow) => [row.owner_email] },
        ],
        selection,
        onChange: (next: FacetSelection) =>
          update({
            state: (next.state ?? []).join(',') || undefined,
            owner: (next.owner ?? []).join(',') || undefined,
          }),
      }}
      display={{
        ordering: {
          items: ORDERINGS,
          value: search.sort ?? 'idle',
          onChange: (next) => update({ sort: next === 'idle' ? undefined : next }),
        },
      }}
      query={{
        data: apps.data,
        isPending: apps.isPending,
        isError: apps.isError,
        error: apps.error,
      }}
      body={{
        columns: COLUMNS,
        rowKey: (row) => row.slug,
        rowActions: {
          label: (row) => `Actions for ${row.name}`,
          menu: (row) => [
            { label: 'Open details', href: `/apps/detail/${row.slug}` },
            {
              label: 'Transfer ownership…',
              disabled: row.kind === 'linked',
              onSelect: () => setTransferring(row),
            },
            {
              label: 'Delete…',
              danger: true,
              onSelect: () => setDeleting(row),
            },
          ],
        },
        messages: {
          loading: 'Loading apps…',
          empty: <p>No apps on this instance yet.</p>,
          failed: apps.error ? 'Failed to load: ' + readableError(apps.error) : undefined,
        },
      }}
    >
      {transferring && (
        <TransferDialog
          app={transferring}
          transfer={(to, confirmed) => client.transfer(transferring.slug, to, confirmed)}
          onClose={() => setTransferring(null)}
          onDone={(result) => {
            setTransferring(null)
            setTransferred(result)
            toast.success(`${result.slug} now belongs to ${result.new_owner_email}`)
            void refresh()
          }}
        />
      )}
      {transferred && (
        <ResultDialog title="Ownership transferred" onClose={() => setTransferred(null)}>
          <p>
            {transferred.slug} moved from {transferred.previous_owner_email} to{' '}
            <strong>{transferred.new_owner_email}</strong>.
          </p>
          <p>{transferred.notice}</p>
          {transferred.redeploy_required && (
            <p>The app was stopped. Redeploy it to start it again.</p>
          )}
          {!transferred.new_owner_can_deploy && (
            <p>
              {transferred.new_owner_email} cannot deploy apps yet: grant &apos;Build apps&apos; in
              Access.
            </p>
          )}
        </ResultDialog>
      )}
      {cleaning && (
        <CleanupDialog
          collect={client.collect}
          onClose={() => setCleaning(false)}
          onDeleted={(result) => {
            setCleaning(false)
            setCleaned(result)
            toast.success(`Deleted ${plural(result.deleted.length, 'app', 'apps')}`)
            void refresh()
          }}
        />
      )}
      {cleaned && (
        <ResultDialog title="Unused apps removed" onClose={() => setCleaned(null)}>
          <p>Deleted {plural(cleaned.deleted.length, 'app', 'apps')}.</p>
          {cleaned.tables_deleted > 0 && (
            <p>
              Also deleted the {plural(cleaned.tables_deleted, 'table', 'tables')} these apps
              collected.
            </p>
          )}
          {cleaned.tables_kept > 0 && (
            <p>
              Kept the {plural(cleaned.tables_kept, 'table', 'tables')} these apps collected; they
              stay in the catalog.
            </p>
          )}
          {(cleaned.skipped ?? []).length > 0 && (
            <p>Skipped because they are no longer unused: {(cleaned.skipped ?? []).join(', ')}.</p>
          )}
          {(cleaned.remaining ?? 0) > 0 && (
            <p>{cleaned.remaining} more match. Run the cleanup again to continue.</p>
          )}
          {cleaned.failed.length > 0 && (
            <>
              <p>{plural(cleaned.failed.length, 'app', 'apps')} could not be deleted:</p>
              <ul>
                {cleaned.failed.map((entry) => (
                  <li key={entry.slug}>
                    {entry.slug}: {entry.error}
                  </li>
                ))}
              </ul>
            </>
          )}
        </ResultDialog>
      )}
      {deleting && (
        <DeleteAppDialog
          app={deleting}
          busy={remove.isPending}
          onClose={() => setDeleting(null)}
          onConfirm={(deleteTables) => remove.mutate({ app: deleting, deleteTables })}
        />
      )}
    </IndexPage>
  )
}
