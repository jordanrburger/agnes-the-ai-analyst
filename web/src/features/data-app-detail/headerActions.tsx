import { Checkbox, Link, TextInput } from '@keboola/design'
import { IconButton } from '../../patterns/IconButton'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { dataAppDetailApi } from './api'
import { CollaboratorsEditor } from './collaborators'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY, SHARING_QUERY_KEYS, TABLES_QUERY_KEY } from './keys'
import { canOpenApp } from '../artifacts-filters/appRows'
import { useLookNext } from '../../patterns/look'
import type { DataAppDetail } from './types'

export interface DataAppHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  openShare?: () => void
  menu?: OverflowMenuItem[]
  dialog: ReactNode
}

function errMessage(error: unknown): string {
  return humanError(error)
}

export function useDataAppHeaderActions(
  api: ApiClient,
  slug: string,
  app: DataAppDetail | undefined,
  canManage: boolean,
): DataAppHeaderActions | undefined {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [confirmingStop, setConfirmingStop] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [typedSlug, setTypedSlug] = useState('')
  const [deleteTables, setDeleteTables] = useState(false)
  const ownedTables = useQuery({
    queryKey: TABLES_QUERY_KEY(slug),
    queryFn: () => client.tables(slug),
    enabled: confirmingDelete && app?.kind === 'hosted' && !app.is_draft,
  })
  const tableCount = ownedTables.data?.tables.length ?? 0
  const navigate = useNavigate()
  const lookNext = useLookNext()
  const invalidate = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(slug) }),
      queryClient.invalidateQueries({ queryKey: LOGS_QUERY_KEY(slug) }),
    ])

  const deploy = useMutation({
    mutationFn: (draft: boolean) => client.deploy(slug, draft),
    onSuccess: () => {
      toast('Deployed', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })
  const stop = useMutation({
    mutationFn: () => client.stop(slug),
    onSuccess: () => {
      setConfirmingStop(false)
      toast('Stopped', 'success')
      return invalidate()
    },
    onError: (e: unknown) => {
      setConfirmingStop(false)
      toast.error(errMessage(e))
    },
  })

  const remove = useMutation({
    mutationFn: () =>
      app?.is_draft && app.parent_slug
        ? client.removeDraft(app.parent_slug, slug)
        : client.remove(slug, deleteTables),
    onSuccess: () => {
      toast('App deleted', 'success')
      void navigate({ to: '/apps' })
    },
    onError: (e: unknown) => {
      setConfirmingDelete(false)
      toast.error(errMessage(e))
    },
  })

  if (!app) return undefined

  const openButton = (variant: 'primary' | 'secondary') =>
    canOpenApp(app) ? (
      <IconButton asChild variant={variant} label="Open the app in a new tab">
        <Link href={app.url}>Open ↗</Link>
      </IconButton>
    ) : undefined
  const secondaryAction = openButton('secondary')
  const copyLinkItem: OverflowMenuItem = {
    label: 'Copy link',
    onSelect: () => {
      void navigator.clipboard
        .writeText(new URL(app.url, window.location.origin).toString())
        .then(() => toast('Link copied', 'success'))
    },
  }
  // Discuss in Agnes needs the SAME owner-or-Admin + authoring grant the
  // chat profile itself re-checks (app/chat/profile_context.py
  // `_data_app_discuss_context`), so it is only ever offered where
  // `canManage` already gates every other build/edit action on this page —
  // never to a viewer who would just get a 403 for clicking it.
  const discussItem: OverflowMenuItem = {
    label: 'Discuss in Agnes',
    href: `/chat?data_app=${encodeURIComponent(app.slug)}`,
  }

  if (!canManage)
    return lookNext
      ? { primaryAction: openButton('primary'), menu: [copyLinkItem], dialog: null }
      : { secondaryAction, menu: [copyLinkItem], dialog: null }

  const canOwn = app.my_role === undefined || app.my_role === 'owner' || app.my_role === 'admin'
  const shareItem: OverflowMenuItem = { label: 'Share…', onSelect: () => setSharing(true) }
  const shareDialog = sharing ? (
    <ShareDialog
      api={api}
      request={{ resourceType: 'data_app', resourceId: app.slug, title: app.name }}
      onClose={() => setSharing(false)}
      onDeclinesSeen={() => undefined}
      extra={app.is_draft ? undefined : <CollaboratorsEditor api={api} slug={app.slug} />}
      onSaved={() => {
        setSharing(false)
        void invalidate()
        for (const queryKey of SHARING_QUERY_KEYS(slug)) {
          void queryClient.invalidateQueries({ queryKey })
        }
      }}
    />
  ) : null
  const openShare = () => setSharing(true)
  if (app.kind !== 'hosted') {
    return {
      secondaryAction,
      openShare,
      menu: [discussItem, shareItem, copyLinkItem],
      dialog: shareDialog,
    }
  }

  const primaryAction = (
    <IconButton
      variant="primary"
      disabled={deploy.isPending}
      label={
        app.state === 'running'
          ? 'Deploy the latest code again'
          : 'Deploy the latest code and start the app'
      }
      onClick={() => deploy.mutate(app.is_draft === true)}
    >
      {deploy.isPending ? 'Working…' : app.state === 'running' ? 'Redeploy' : 'Deploy'}
    </IconButton>
  )
  const dialog = (
    <>
      <ConfirmAction
        open={confirmingStop}
        title={`Stop ${app.name}?`}
        body={`${app.name} stops serving at ${app.url} until you deploy it again. Nobody can open it in the meantime.`}
        confirmLabel="Stop app"
        busy={stop.isPending}
        tone="danger"
        onCancel={() => setConfirmingStop(false)}
        onConfirm={() => stop.mutate()}
      />
      <ConfirmAction
        open={confirmingDelete}
        title={`Delete "${app.name}"?`}
        body={
          app.is_draft
            ? "This permanently removes the app, its deployments, secrets and files. Type the app's slug to confirm."
            : "This permanently removes the app, the code and git history Agnes hosts for it, its deployments, secrets, files and sharing. Type the app's slug to confirm."
        }
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={remove.isPending}
        confirmDisabled={typedSlug !== app.slug}
        tone="danger"
        onCancel={() => {
          setConfirmingDelete(false)
          setTypedSlug('')
          setDeleteTables(false)
        }}
        onConfirm={() => remove.mutate()}
      >
        <TextInput
          aria-label="Type the app's slug to confirm"
          value={typedSlug}
          onValueChange={setTypedSlug}
          placeholder={app.slug}
        />
        {tableCount > 0 && (
          <Checkbox checked={deleteTables} onCheckedChange={(on) => setDeleteTables(on === true)}>
            Also delete the {tableCount} {tableCount === 1 ? 'table' : 'tables'} this app collected.
            Left unchecked, they stay in the catalog.
          </Checkbox>
        )}
      </ConfirmAction>
      {shareDialog}
    </>
  )
  return {
    primaryAction,
    secondaryAction,
    openShare,
    menu: [
      discussItem,
      shareItem,
      copyLinkItem,
      ...(app.state === 'stopped'
        ? []
        : [{ label: 'Stop app', danger: true, onSelect: () => setConfirmingStop(true) }]),
      ...(canOwn || app.is_draft
        ? [{ label: 'Delete app', danger: true, onSelect: () => setConfirmingDelete(true) }]
        : []),
    ],
    dialog,
  }
}
