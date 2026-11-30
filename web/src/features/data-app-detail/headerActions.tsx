import { Checkbox, TextInput } from '@keboola/design'
import { IconButton } from '../../patterns/IconButton'
import { AppLink } from '../../patterns/AppLink'
import { startLastWorking } from './lastWorking'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { dataAppDetailApi } from './api'
import { CollaboratorsEditor } from './collaborators'
import { DeleteAppChoiceDialog } from './DeleteAppChoiceDialog'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY, SHARING_QUERY_KEYS, TABLES_QUERY_KEY } from './keys'
import { canOpenApp, needsStandaloneOpen } from '../artifacts-filters/appRows'
import { useLookNext } from '../../patterns/look'
import type { DataAppDetail } from './types'
import { DeployConfirm } from './DeployConfirm'
import { refreshDeployedState } from './refreshDeployedState'
import { pluralize } from '../../patterns/pluralize'
import { TEXT_LINK } from '../../patterns/textLink'

export interface DataAppHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  openShare?: () => void
  menu?: OverflowMenuItem[]
  dialog: ReactNode
}

export type DataAppActionTarget = Pick<
  DataAppDetail,
  | 'is_draft'
  | 'kind'
  | 'can_author'
  | 'my_role'
  | 'name'
  | 'parent_slug'
  | 'reachable'
  | 'slug'
  | 'state'
  | 'deployed_sha'
  | 'last_deploy_at'
  | 'repo_branch'
  | 'repo_mode'
  | 'trashed_at'
  | 'url'
>

function errMessage(error: unknown): string {
  return humanError(error)
}

export function useDataAppHeaderActions(
  api: ApiClient,
  slug: string,
  app: DataAppActionTarget | undefined,
  canManage: boolean,
  canDiscuss: boolean,
  trashEnabled = false,
  shareLink = false,
  inAgnesView = false,
  fromList = false,
): DataAppHeaderActions | undefined {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const [confirmingStop, setConfirmingStop] = useState(false)
  const [confirmingDeploy, setConfirmingDeploy] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [choosingRemoval, setChoosingRemoval] = useState(false)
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
      queryClient.invalidateQueries({ queryKey: ['data-apps'] }),
    ])

  const deploy = useMutation({
    mutationFn: ({ draft, sha }: { draft: boolean; sha?: string | null }) =>
      client.deploy(slug, draft, sha),
    onSuccess: () => {
      setConfirmingDeploy(false)
      toast('Deployed', 'success')
      return Promise.all([invalidate(), refreshDeployedState(queryClient, slug)])
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })
  const startApp = useMutation({
    mutationFn: () => startLastWorking(client, slug, app?.deployed_sha),
    onSuccess: () => {
      toast('Starting the version that was live', 'success')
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
      if (fromList) void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
      else void navigate({ to: '/apps' })
    },
    onError: (e: unknown) => {
      setConfirmingDelete(false)
      toast.error(errMessage(e))
    },
  })

  const trash = useMutation({
    mutationFn: () => client.trash(slug),
    onSuccess: () => {
      setChoosingRemoval(false)
      toast('Moved to trash. Restore it from the Trash in Artifacts.', 'success')
      if (fromList) void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
      else void navigate({ to: '/artifacts', search: { status: 'trashed' } })
    },
    onError: (e: unknown) => {
      setChoosingRemoval(false)
      toast.error(errMessage(e))
    },
  })
  const restore = useMutation({
    mutationFn: () => client.restore(slug),
    onSuccess: () => {
      toast('Restored from trash', 'success')
      return invalidate()
    },
    onError: (e: unknown) => toast.error(errMessage(e)),
  })

  if (!app) return undefined

  const openButton = (variant: 'primary' | 'secondary') =>
    canOpenApp(app) ? (
      <IconButton asChild variant={variant} label="Open the app in a new tab">
        <AppLink href={app.url} external className={TEXT_LINK}>
          Open
        </AppLink>
      </IconButton>
    ) : undefined
  const secondaryAction = openButton('secondary')
  const copyLinkItem: OverflowMenuItem = {
    label: 'Copy link',
    onSelect: () => {
      void copyText(new URL(app.url, window.location.origin).toString(), { copied: 'Link copied' })
    },
  }
  const discussItem: OverflowMenuItem | null =
    canDiscuss && app.kind === 'hosted'
      ? { label: 'Discuss in Agnes', href: `/chat?data_app=${encodeURIComponent(app.slug)}` }
      : null

  const opensInAgnes =
    inAgnesView && app.kind === 'hosted' && !app.is_draft && !needsStandaloneOpen(app)
  const openInAgnesButton = opensInAgnes ? (
    <IconButton asChild variant="primary" label={`Open ${app.name} inside Agnes`}>
      <AppLink href={`/apps/view/${encodeURIComponent(app.slug)}`}>Open</AppLink>
    </IconButton>
  ) : undefined
  const newTabItems: OverflowMenuItem[] =
    opensInAgnes && canOpenApp(app)
      ? [{ label: 'Open in a new tab', href: app.url, external: true }]
      : []

  if (!canManage)
    return opensInAgnes
      ? { primaryAction: openInAgnesButton, menu: [...newTabItems, copyLinkItem], dialog: null }
      : lookNext
        ? { primaryAction: openButton('primary'), menu: [copyLinkItem], dialog: null }
        : { secondaryAction, menu: [copyLinkItem], dialog: null }

  const canOwn = app.my_role === undefined || app.my_role === 'owner' || app.my_role === 'admin'
  const permanentDialog = (
    <ConfirmAction
      open={confirmingDelete}
      title={`Delete "${app.name}" permanently?`}
      body={
        app.is_draft
          ? "This permanently removes the app, its deployments, secrets and files. Type the app's slug to confirm."
          : "This permanently removes the app, the code and git history Agnes hosts for it, its deployments, secrets, files and sharing. It cannot be undone. Type the app's slug to confirm."
      }
      confirmLabel="Delete permanently"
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
          Also delete the {pluralize(tableCount, 'table')} this app collected. Left unchecked, they
          stay in the catalog.
        </Checkbox>
      )}
    </ConfirmAction>
  )
  if (app.trashed_at) {
    return canOwn
      ? {
          primaryAction: (
            <IconButton
              variant="primary"
              disabled={restore.isPending}
              label="Restore the app from trash"
              onClick={() => restore.mutate()}
            >
              {restore.isPending ? 'Restoring…' : 'Restore from trash'}
            </IconButton>
          ),
          menu: [
            {
              label: 'Delete permanently…',
              danger: true,
              onSelect: () => setConfirmingDelete(true),
            },
          ],
          dialog: permanentDialog,
        }
      : { dialog: null }
  }
  const trashFlow = trashEnabled && !app.is_draft
  const shareItem: OverflowMenuItem = { label: 'Share…', onSelect: () => setSharing(true) }
  const shareDialog = sharing ? (
    <ShareDialog
      api={api}
      request={{
        resourceType: 'data_app',
        resourceId: app.slug,
        title: app.name,
        linkUrl:
          shareLink && canOpenApp(app) ? new URL(app.url, window.location.origin).toString() : null,
      }}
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
      menu: [shareItem, copyLinkItem],
      dialog: shareDialog,
    }
  }

  const canDeploy = app.can_author !== false
  const canStart = canDeploy && app.state === 'stopped' && Boolean(app.deployed_sha)
  const deployLabel = startApp.isPending
    ? 'Starting…'
    : deploy.isPending
      ? 'Working…'
      : canStart
        ? 'Start'
        : app.state === 'running'
          ? 'Redeploy'
          : 'Deploy'
  const neverDeployed = app.state === 'created'
  const replacesLive =
    app.is_draft !== true &&
    (Boolean(app.deployed_sha) || (app.repo_mode === 'external' && Boolean(app.last_deploy_at)))
  const shipLatest = () =>
    replacesLive ? setConfirmingDeploy(true) : deploy.mutate({ draft: app.is_draft === true })
  const deployButton = (
    <IconButton
      variant="primary"
      disabled={deploy.isPending || startApp.isPending}
      disabledReason={
        canDeploy
          ? undefined
          : 'Starting or deploying needs the Build apps permission. Ask the owner.'
      }
      label={
        canStart
          ? 'Start the app on the version that was live'
          : app.state === 'running'
            ? 'Deploy the latest code again'
            : 'Deploy the latest code and start the app'
      }
      onClick={() => (canStart ? startApp.mutate() : shipLatest())}
    >
      {deployLabel}
    </IconButton>
  )
  const primaryAction =
    opensInAgnes && !neverDeployed && !canStart ? openInAgnesButton : deployButton
  const deployItems: OverflowMenuItem[] = canStart
    ? [
        {
          label: 'Deploy the latest code',
          disabled: deploy.isPending,
          onSelect: () => setConfirmingDeploy(true),
        },
      ]
    : primaryAction === deployButton
      ? []
      : [
          {
            label: deployLabel,
            disabled: deploy.isPending,
            onSelect: shipLatest,
          },
        ]
  const dialog = (
    <>
      {replacesLive && (
        <DeployConfirm
          api={api}
          app={app}
          open={confirmingDeploy}
          busy={deploy.isPending}
          onCancel={() => setConfirmingDeploy(false)}
          onConfirm={(sha) => deploy.mutate({ draft: false, sha })}
        />
      )}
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
      {permanentDialog}
      {trashFlow && (
        <DeleteAppChoiceDialog
          open={choosingRemoval}
          appName={app.name}
          busy={trash.isPending}
          onTrash={() => trash.mutate()}
          onDelete={() => {
            setChoosingRemoval(false)
            setConfirmingDelete(true)
          }}
          onCancel={() => setChoosingRemoval(false)}
        />
      )}
      {shareDialog}
    </>
  )
  return {
    primaryAction,
    secondaryAction: opensInAgnes ? undefined : secondaryAction,
    openShare,
    menu: [
      ...deployItems,
      ...newTabItems,
      ...(discussItem ? [discussItem] : []),
      shareItem,
      copyLinkItem,
      ...(app.state === 'stopped'
        ? []
        : [{ label: 'Stop app', danger: true, onSelect: () => setConfirmingStop(true) }]),
      ...(canOwn || app.is_draft
        ? [
            {
              label: trashFlow ? 'Move to trash…' : 'Delete app',
              danger: true,
              onSelect: () => (trashFlow ? setChoosingRemoval(true) : setConfirmingDelete(true)),
            },
          ]
        : []),
    ],
    dialog,
  }
}
