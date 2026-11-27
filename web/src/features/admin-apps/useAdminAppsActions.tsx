import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { ApiError } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import {
  OverflowMenu,
  ResultDialog,
  type OverflowMenuItem,
  type PrimaryAction,
} from '../../patterns'
import type { ArtifactRowData } from '../artifacts-filters/types'
import { DeleteAppChoiceDialog } from '../data-app-detail/DeleteAppChoiceDialog'
import { appDetailPage } from '../data-app-detail/paths'
import type { AppListApp } from '../data-apps-index/types'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import {
  APPS_KEY,
  adminAppsApi,
  readableError,
  type AdminAppRow,
  type GcResult,
  type TransferResult,
} from './api'
import { CleanupDialog } from './CleanupDialog'
import { DeleteAppDialog } from './DeleteAppDialog'
import { toListApp } from './listApp'
import { TransferDialog } from './TransferDialog'

export function useAdminAppsActions(api: ApiClient, bootstrap: Bootstrap) {
  const trashEnabled = bootstrap.switches?.data_app_trash === true
  const client = useMemo(() => adminAppsApi(api), [api])
  const queryClient = useQueryClient()
  const [transferring, setTransferring] = useState<AdminAppRow | null>(null)
  const [deleting, setDeleting] = useState<AdminAppRow | null>(null)
  const [removing, setRemoving] = useState<AdminAppRow | null>(null)
  const [cleaning, setCleaning] = useState(false)
  const [transferred, setTransferred] = useState<TransferResult | null>(null)
  const [cleaned, setCleaned] = useState<GcResult | null>(null)

  const refresh = () => queryClient.invalidateQueries({ queryKey: APPS_KEY })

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
  const trash = useMutation({
    mutationFn: (app: AdminAppRow) => client.trash(app.slug),
    onSuccess: (_result, app) => {
      toast.success(`Moved ${app.name} to trash`)
      setRemoving(null)
      return refresh()
    },
    onError: (error: ApiError) => {
      setRemoving(null)
      toast.error('Moving to trash failed: ' + readableError(error))
    },
  })
  const restore = useMutation({
    mutationFn: (app: AdminAppRow) => client.restore(app.slug),
    onSuccess: (_result, app) => {
      toast.success(`Restored ${app.name} from trash`)
      return refresh()
    },
    onError: (error: ApiError) => toast.error('Restore failed: ' + readableError(error)),
  })

  const actions = (app: AppListApp): OverflowMenuItem[] => {
    const row = app.admin
    if (!row) return []
    return [
      {
        label: 'Transfer ownership…',
        disabled: row.kind === 'linked',
        disabledReason: 'A linked app runs elsewhere, so its ownership cannot move here.',
        onSelect: () => setTransferring(row),
      },
      ...(row.trashed_at
        ? [{ label: 'Restore from trash', onSelect: () => restore.mutate(row) }]
        : []),
      {
        label: row.trashed_at
          ? 'Delete permanently…'
          : trashEnabled && row.kind === 'hosted'
            ? 'Move to trash…'
            : 'Delete…',
        danger: true,
        onSelect: () =>
          trashEnabled && row.kind === 'hosted' && !row.trashed_at
            ? setRemoving(row)
            : setDeleting(row),
      },
    ]
  }

  const rowMenu = (row: ArtifactRowData): ReactNode => {
    const app = row.app as AppListApp
    return (
      <OverflowMenu
        label={`Actions for ${app.name}`}
        items={[{ label: 'Open details', href: appDetailPage(app.slug, true) }, ...actions(app)]}
      />
    )
  }

  const primaryAction: PrimaryAction = {
    label: 'Remove unused apps',
    onClick: () => setCleaning(true),
  }

  const dialogs = (
    <>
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
            toast.success(`Deleted ${pluralize(result.deleted.length, 'app', 'apps')}`)
            void refresh()
          }}
        />
      )}
      {cleaned && (
        <ResultDialog title="Unused apps removed" onClose={() => setCleaned(null)}>
          <p>Deleted {pluralize(cleaned.deleted.length, 'app', 'apps')}.</p>
          {cleaned.tables_deleted > 0 && (
            <p>
              Also deleted the {pluralize(cleaned.tables_deleted, 'table', 'tables')} these apps
              collected.
            </p>
          )}
          {cleaned.tables_kept > 0 && (
            <p>
              Kept the {pluralize(cleaned.tables_kept, 'table', 'tables')} these apps collected;
              they stay in the catalog.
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
              <p>{pluralize(cleaned.failed.length, 'app', 'apps')} could not be deleted:</p>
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
      {removing && (
        <DeleteAppChoiceDialog
          open
          appName={removing.name}
          busy={trash.isPending}
          onTrash={() => trash.mutate(removing)}
          onDelete={() => {
            setDeleting(removing)
            setRemoving(null)
          }}
          onCancel={() => setRemoving(null)}
        />
      )}
      {deleting && (
        <DeleteAppDialog
          app={deleting}
          busy={remove.isPending}
          onClose={() => setDeleting(null)}
          onConfirm={(deleteTables) => remove.mutate({ app: deleting, deleteTables })}
        />
      )}
    </>
  )

  const source = useMemo(
    () => ({
      queryKey: APPS_KEY,
      load: async () => ({ enabled: true, apps: (await client.list()).map(toListApp) }),
    }),
    [client],
  )

  return { source, rowMenu, panelMenu: actions, primaryAction, dialogs }
}
