import { Button, TextInput } from '@keboola/design'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { dataAppDetailApi } from './api'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY, SHARING_QUERY_KEYS } from './keys'
import type { DataAppDetail } from './types'

export interface DataAppHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  openShare?: () => void
  menu?: OverflowMenuItem[]
  dialog: ReactNode
}

function errMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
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
  const navigate = useNavigate()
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
    onError: (e: unknown) => toast('Failed: ' + errMessage(e), 'error'),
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
      toast('Failed: ' + errMessage(e), 'error')
    },
  })

  const remove = useMutation({
    mutationFn: () =>
      app?.is_draft && app.parent_slug
        ? client.removeDraft(app.parent_slug, slug)
        : client.remove(slug),
    onSuccess: () => {
      toast('App deleted', 'success')
      void navigate({ to: '/apps' })
    },
    onError: (e: unknown) => {
      setConfirmingDelete(false)
      toast('Failed: ' + errMessage(e), 'error')
    },
  })

  if (!app) return undefined

  const secondaryAction = app.reachable ? (
    <Button asChild variant="secondary">
      <a href={app.url} target="_blank" rel="noopener noreferrer">
        Open ↗
      </a>
    </Button>
  ) : undefined
  const copyLinkItem: OverflowMenuItem = {
    label: 'Copy link',
    onSelect: () => {
      void navigator.clipboard
        .writeText(new URL(app.url, window.location.origin).toString())
        .then(() => toast('Link copied', 'success'))
    },
  }

  if (!canManage) return { secondaryAction, menu: [copyLinkItem], dialog: null }

  const shareItem: OverflowMenuItem = { label: 'Share…', onSelect: () => setSharing(true) }
  const shareDialog = sharing ? (
    <ShareDialog
      api={api}
      request={{ resourceType: 'data_app', resourceId: app.slug, title: app.name }}
      onClose={() => setSharing(false)}
      onDeclinesSeen={() => undefined}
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
    return { secondaryAction, openShare, menu: [shareItem, copyLinkItem], dialog: shareDialog }
  }

  const primaryAction = (
    <Button
      type="button"
      variant="primary"
      disabled={deploy.isPending}
      onClick={() => deploy.mutate(app.is_draft === true)}
    >
      {deploy.isPending ? 'Working…' : app.state === 'running' ? 'Redeploy' : 'Deploy'}
    </Button>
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
        body="This permanently removes the app, its deployments, secrets and files. Type the app's slug to confirm."
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={remove.isPending}
        confirmDisabled={typedSlug !== app.slug}
        tone="danger"
        onCancel={() => {
          setConfirmingDelete(false)
          setTypedSlug('')
        }}
        onConfirm={() => remove.mutate()}
      >
        <TextInput
          aria-label="Type the app's slug to confirm"
          value={typedSlug}
          onValueChange={setTypedSlug}
          placeholder={app.slug}
        />
      </ConfirmAction>
      {shareDialog}
    </>
  )
  return {
    primaryAction,
    secondaryAction,
    openShare,
    menu: [
      shareItem,
      copyLinkItem,
      ...(app.state === 'stopped'
        ? []
        : [{ label: 'Stop app', danger: true, onSelect: () => setConfirmingStop(true) }]),
      { label: 'Delete app', danger: true, onSelect: () => setConfirmingDelete(true) },
    ],
    dialog,
  }
}
