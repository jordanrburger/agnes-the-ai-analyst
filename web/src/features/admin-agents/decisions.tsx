import { FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useMutation, type QueryClient } from '@tanstack/react-query'
import { useId, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { humanError, placeErrors } from '../../api/errorMessages'
import type { ToastKind } from '../../patterns/toast'
import { ConfirmAction } from '../../patterns'
import { DELETED_USER_LABEL } from '../../patterns/personLabel'
import { ApprovalLines, ApprovalScope } from '../agent-sharing/ApprovalLines'
import { confirmWord, summaryLines } from '../agent-sharing/reviewModel'
import { groupLabel, ownerLabel, ownerShortName, type PendingActions } from './PendingBlock'
import type { adminAgentsApi } from './api'
import type { AdminAgentPendingShare, AdminAgentRow, ShareDecision, SharePreview } from './types'

type Step =
  | {
      kind: 'approve'
      row: AdminAgentRow
      request: AdminAgentPendingShare
      preview?: SharePreview
    }
  | { kind: 'decline'; row: AdminAgentRow; request: AdminAgentPendingShare }

interface Deps {
  client: ReturnType<typeof adminAgentsApi>
  queryClient: QueryClient
  queryKey: readonly unknown[]
  toast: (text: string, kind?: ToastKind) => void
  /** True when the screen itself shows the outcome (the review drawer's strip), so the
      success toast would only repeat it and cover the drawer's buttons. */
  quietSuccess?: () => boolean
  /** After a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
}

interface Vars {
  row: AdminAgentRow
  request: AdminAgentPendingShare
  decision: ShareDecision
  note: string
}

function requesterDeleted(row: AdminAgentRow, request: AdminAgentPendingShare): boolean {
  return request.requested_by_owner
    ? row.owner_state === 'missing'
    : request.requested_by_email === DELETED_USER_LABEL
}

/** What approving means: the title, and the same “If you approve” lines the review panel shows
    (from the same server data, so the numbers match). A high-severity approval also asks for a
    typed word first. */
export function approveCopy(
  row: AdminAgentRow,
  request: AdminAgentPendingShare,
  preview?: SharePreview,
) {
  const group = request.is_everyone ? 'everyone' : request.group
  const severity = preview?.severity ?? request.severity ?? null
  return {
    title: request.is_everyone
      ? `Approve “${row.name}” for everyone?`
      : `Approve “${row.name}” for ${group}?`,
    lines: summaryLines({ row, request }, preview, { withNew: true }),
    severity,
    word: severity === 'high' ? confirmWord(request) : null,
    confirmLabel: severity === 'high' && request.is_everyone ? 'Approve for everyone' : 'Approve',
  }
}

/** Approve / decline of an agent-share request: the two confirmation dialogs,
    the mutation and its toasts. Returns the handlers for the request blocks and
    the dialogs to render (inside the side panel when one is open, so they
    stack above it). */
export function useShareDecisions({
  client,
  queryClient,
  queryKey,
  toast,
  quietSuccess,
  onDecided,
}: Deps) {
  const reasonId = useId()
  const confirmId = useId()
  const [step, setStep] = useState<Step | null>(null)
  const [reason, setReason] = useState('')
  const [typed, setTyped] = useState('')

  const close = () => {
    setStep(null)
    setReason('')
    setTyped('')
  }

  const mutation = useMutation({
    mutationFn: ({ request, decision, note }: Vars) =>
      client.decide(request.request_id, decision, note),
    onSuccess: (_result, { row, request, decision, note }) => {
      const owner = ownerShortName(row)
      const who = row.owner_name ? owner : 'The owner'
      const deleted = requesterDeleted(row, request)
      if (!quietSuccess?.()) {
        if (decision === 'approve') {
          const group = request.is_everyone ? 'Everyone' : request.group
          const result = `${group} can now use “${row.name}”.`
          toast(deleted ? result : `${result} ${who} gets a notification.`, 'success')
        } else {
          toast(
            deleted
              ? 'Declined.'
              : `Declined. ${who} gets a notification${note ? ' with your reason' : ''}.`,
            'success',
          )
        }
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
      if (error instanceof ApiError && error.status === 409) {
        const text = humanError(error)
        toast(/[.!?]$/.test(text) ? text : `${text}.`, 'error')
        close()
        return queryClient.invalidateQueries({ queryKey })
      }
    },
  })
  const placed = placeErrors(mutation.error, { note: [] })
  const rest = placed.rest && `Could not save the decision: ${placed.rest} Nothing was changed.`

  const busy = mutation.isPending
  // A second click (or Enter) before the first save settles must not decide twice,
  // and not the request the panel advances to either.
  const inFlight = useRef(false)
  const run = (
    row: AdminAgentRow,
    request: AdminAgentPendingShare,
    decision: ShareDecision,
    note = '',
  ) => {
    if (inFlight.current) return
    inFlight.current = true
    mutation.mutate(
      { row, request, decision, note: note.trim() },
      { onSettled: () => (inFlight.current = false) },
    )
  }

  const actions: PendingActions = {
    busy,
    onApprove: (row, request, preview) => {
      if (!mutation.isPending) mutation.reset()
      setTyped('')
      setStep({ kind: 'approve', row, request, preview })
    },
    onDecline: (row, request) => {
      if (!mutation.isPending) mutation.reset()
      setReason('')
      setStep({ kind: 'decline', row, request })
    },
  }

  let dialogs: ReactNode = null
  if (step?.kind === 'approve') {
    const copy = approveCopy(step.row, step.request, step.preview)
    const confirmed = copy.word === null || typed.trim().toLowerCase() === copy.word.toLowerCase()
    dialogs = (
      <ConfirmAction
        open
        title={copy.title}
        confirmLabel={copy.confirmLabel}
        tone="primary"
        confirmDisabled={!confirmed}
        initialFocusId={copy.word !== null ? confirmId : undefined}
        busy={busy}
        error={rest}
        onCancel={close}
        onConfirm={() => run(step.row, step.request, 'approve')}
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          <ApprovalLines lines={copy.lines} flat />
          <ApprovalScope owner={ownerShortName(step.row)} flat />
          {copy.word !== null && (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <Label htmlFor={confirmId}>
                Type <b>{copy.word}</b> to confirm.
              </Label>
              <TextInput id={confirmId} value={typed} onValueChange={setTyped} autoComplete="off" />
            </div>
          )}
        </div>
      </ConfirmAction>
    )
  } else if (step?.kind === 'decline') {
    const target = step.request.is_everyone ? 'everyone' : groupLabel(step.request)
    dialogs = (
      <ConfirmAction
        open
        title={`Decline sharing “${step.row.name}” with ${target}?`}
        confirmLabel="Decline"
        initialFocusId={reasonId}
        busy={busy}
        error={rest}
        onCancel={close}
        onConfirm={() => run(step.row, step.request, 'reject', reason)}
      >
        <div
          className="tw:flex tw:flex-col tw:gap-2"
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault()
              if (!busy) run(step.row, step.request, 'reject', reason)
            }
          }}
        >
          <FormGroup state={placed.at('note') ? 'error' : 'default'} className="tw:gap-2">
            <Label htmlFor={reasonId}>
              Reason (optional)
              {!requesterDeleted(step.row, step.request) &&
                ` — ${ownerLabel(step.row)} sees it next to the group`}
            </Label>
            <Textarea
              id={reasonId}
              value={reason}
              onValueChange={setReason}
              maxLength={500}
              minRows={3}
              maxRows={8}
            />
            {placed.at('note') && (
              <FormGroup.Error role="alert">{placed.at('note')}</FormGroup.Error>
            )}
          </FormGroup>
        </div>
      </ConfirmAction>
    )
  }
  return { actions, dialogs }
}
