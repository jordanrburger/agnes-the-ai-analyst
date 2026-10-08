import { Label, Textarea } from '@keboola/design'
import { useMutation, type QueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import type { ToastKind } from '../../components/Toaster'
import { ConfirmAction } from '../../patterns'
import { firstName, groupLabel, ownerLabel, type PendingActions } from './PendingBlock'
import type { adminAgentsApi } from './api'
import type { AdminAgentPendingShare, AdminAgentRow, ShareDecision } from './types'

type Step =
  | { kind: 'approve-everyone'; row: AdminAgentRow; request: AdminAgentPendingShare }
  | { kind: 'decline'; row: AdminAgentRow; request: AdminAgentPendingShare }

interface Deps {
  client: ReturnType<typeof adminAgentsApi>
  queryClient: QueryClient
  queryKey: readonly unknown[]
  toast: (text: string, kind?: ToastKind) => void
  /** After a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
}

interface Vars {
  row: AdminAgentRow
  request: AdminAgentPendingShare
  decision: ShareDecision
  note: string
}

export function approveEveryoneCopy(row: AdminAgentRow) {
  const owner = row.owner_name ? `${firstName(row.owner_name)}’s` : 'the owner’s'
  const draft = row.status === 'ready' ? '' : ', and it’s still a draft'
  return {
    title: `Let everyone use “${row.name}”?`,
    body: `Every person on this instance can chat with it. It answers with ${owner} data access, limited to what they attached${draft}.`,
  }
}

/** Approve / decline of an agent-share request: the two confirmation dialogs,
    the mutation and its toasts. Returns the handlers for the request blocks and
    the dialogs to render (inside the side panel when one is open, so they
    stack above it). */
export function useShareDecisions({ client, queryClient, queryKey, toast, onDecided }: Deps) {
  const reasonId = useId()
  const [step, setStep] = useState<Step | null>(null)
  const [reason, setReason] = useState('')

  const close = () => {
    setStep(null)
    setReason('')
  }

  const mutation = useMutation({
    mutationFn: ({ request, decision, note }: Vars) =>
      client.decide(request.request_id, decision, note),
    onSuccess: (_result, { row, request, decision, note }) => {
      const owner = firstName(row.owner_name)
      const who = row.owner_name ? owner : 'The owner'
      if (decision === 'approve') {
        const group = request.is_everyone ? 'Everyone' : request.group
        toast(`${group} can now use “${row.name}”. ${who} gets a notification.`, 'success')
      } else {
        toast(
          note
            ? `Declined. ${who} gets a notification with your reason.`
            : `Declined. ${who} gets a notification.`,
          'success',
        )
      }
      close()
      onDecided?.(request.request_id, decision)
      return queryClient.invalidateQueries({ queryKey })
    },
    onError: (error: Error) => {
      if (error instanceof ApiError && error.status === 404) {
        toast('That request was already decided or withdrawn.')
        close()
        return queryClient.invalidateQueries({ queryKey })
      }
      toast(
        `Could not save the decision: ${error.message}. Nothing was changed, try again.`,
        'error',
      )
    },
  })

  const busy = mutation.isPending
  const run = (
    row: AdminAgentRow,
    request: AdminAgentPendingShare,
    decision: ShareDecision,
    note = '',
  ) => mutation.mutate({ row, request, decision, note: note.trim() })

  const actions: PendingActions = {
    busy,
    onApprove: (row, request) => {
      if (request.is_everyone) setStep({ kind: 'approve-everyone', row, request })
      else run(row, request, 'approve')
    },
    onDecline: (row, request) => {
      setReason('')
      setStep({ kind: 'decline', row, request })
    },
  }

  let dialogs: ReactNode = null
  if (step?.kind === 'approve-everyone') {
    const copy = approveEveryoneCopy(step.row)
    dialogs = (
      <ConfirmAction
        open
        title={copy.title}
        body={copy.body}
        confirmLabel="Let everyone use it"
        tone="primary"
        busy={busy}
        onCancel={close}
        onConfirm={() => run(step.row, step.request, 'approve')}
      />
    )
  } else if (step?.kind === 'decline') {
    const target = step.request.is_everyone ? 'everyone' : groupLabel(step.request)
    dialogs = (
      <ConfirmAction
        open
        title={`Decline sharing “${step.row.name}” with ${target}?`}
        confirmLabel="Decline"
        busy={busy}
        onCancel={close}
        onConfirm={() => run(step.row, step.request, 'reject', reason)}
      >
        <div className="tw:flex tw:flex-col tw:gap-2">
          <Label htmlFor={reasonId}>
            Reason (optional) — {ownerLabel(step.row)} sees it next to the group
          </Label>
          <Textarea
            id={reasonId}
            value={reason}
            onValueChange={setReason}
            maxLength={500}
            minRows={3}
            maxRows={8}
          />
        </div>
      </ConfirmAction>
    )
  }
  return { actions, dialogs }
}
