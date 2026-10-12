import { Button, ClipboardButton } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { useAppToast } from '../../components/Toaster'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { dataAppDetailApi } from './api'
import { handoffPrompt } from './handoff'
import { DETAIL_QUERY_KEY, LOGS_QUERY_KEY } from './keys'
import type { DataAppDetail } from './types'

export interface DataAppHeaderActions {
  primaryAction?: ReactNode
  secondaryAction: ReactNode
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
  const toast = useAppToast()
  const [confirmingStop, setConfirmingStop] = useState(false)
  const [sharing, setSharing] = useState(false)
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

  if (!app) return undefined

  const secondaryAction = (
    <ClipboardButton
      text={handoffPrompt(app.slug, app.data_package_ids)}
      tooltip="Copied — paste into Claude Code"
      variant="secondary"
    >
      Open in your local AI
    </ClipboardButton>
  )
  if (!canManage) return { secondaryAction, dialog: null }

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
      }}
    />
  ) : null
  if (app.kind !== 'hosted') return { secondaryAction, menu: [shareItem], dialog: shareDialog }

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
      {shareDialog}
    </>
  )
  return {
    primaryAction,
    secondaryAction,
    menu:
      app.state === 'stopped'
        ? [shareItem]
        : [shareItem, { label: 'Stop app', danger: true, onSelect: () => setConfirmingStop(true) }],
    dialog,
  }
}
