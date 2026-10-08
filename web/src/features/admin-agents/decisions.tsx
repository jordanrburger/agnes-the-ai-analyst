import { Label, Textarea } from '@keboola/design'
import { useMutation, type QueryClient } from '@tanstack/react-query'
import { useId, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import type { ToastKind } from '../../components/Toaster'
import { ConfirmAction } from '../../patterns'
import { firstName, groupLabel, ownerLabel, type PendingActions } from './PendingBlock'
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
  /** After a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
}

interface Vars {
  row: AdminAgentRow
  request: AdminAgentPendingShare
  decision: ShareDecision
  note: string
}

const AREAS = [
  ['tables_mode', 'data'],
  ['plugins_mode', 'skills'],
  ['connections_mode', 'connections'],
  ['memory_mode', 'memory'],
] as const

function joinWords(words: string[]): string {
  return words.length < 2
    ? words.join('')
    : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
}

function listNames(names: string[]): string {
  const shown = names.slice(0, 3).join(', ')
  return names.length > 3 ? `${shown} and ${names.length - 3} more` : shown
}

/** What approving means, in lines: who gets the agent, then one line per
    thing worth knowing. Uses the preview when it loaded, the inventory row
    otherwise. */
export function approveCopy(
  row: AdminAgentRow,
  request: AdminAgentPendingShare,
  preview?: SharePreview,
) {
  const owner = row.owner_name ? firstName(row.owner_name) : 'the owner'
  const possessive = row.owner_name ? `${owner}’s` : 'the owner’s'
  const group = request.is_everyone ? 'Everyone' : request.group
  const n = request.member_count
  const people = typeof n === 'number' ? `${n} ${n === 1 ? 'person' : 'people'}` : ''
  const lines: string[] = []
  if (request.is_everyone) {
    lines.push(
      `Every person on this instance${people ? ` (${people})` : ''} will get “${row.name}” with ${possessive} access.`,
    )
  } else {
    lines.push(
      `${people ? `${people} in ${group} will get` : `People in ${group} will get`} “${row.name}” with ${possessive} access.`,
    )
  }
  const open = preview
    ? preview.everything_areas.map((a) => a as string)
    : AREAS.filter(([field]) => row.reach[field] === 'all').map(([, label]) => label as string)
  if (open.length > 0) {
    lines.push(`It uses everything ${owner} can reach in ${joinWords(open)}, now and later.`)
  }
  if (preview) {
    const acts = preview.items.filter((i) => i.acts_as_owner).map((i) => i.name)
    if (acts.length > 0)
      lines.push(
        `${listNames(acts)} ${acts.length === 1 ? 'runs' : 'run'} with ${possessive} own login.`,
      )
    const change = preview.items.filter((i) => i.can_change_data).map((i) => i.name)
    if (change.length > 0) lines.push(`${listNames(change)} can change data.`)
    const fresh = preview.items.filter((i) => i.group_has === false).map((i) => i.name)
    if (fresh.length > 0) lines.push(`Opens ${listNames(fresh)}, which ${group} doesn’t have yet.`)
  }
  if (row.status !== 'ready') lines.push('It’s still a draft.')
  return {
    title: request.is_everyone ? 'Approve for everyone?' : `Approve for ${group}?`,
    lines,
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
      if (error instanceof ApiError && error.status === 409) {
        // A stale request (agent deleted, owner changed, ...): retrying keeps failing.
        toast(/[.!?]$/.test(error.message) ? error.message : `${error.message}.`, 'error')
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
    onApprove: (row, request, preview) => setStep({ kind: 'approve', row, request, preview }),
    onDecline: (row, request) => {
      setReason('')
      setStep({ kind: 'decline', row, request })
    },
  }

  let dialogs: ReactNode = null
  if (step?.kind === 'approve') {
    const copy = approveCopy(step.row, step.request, step.preview)
    dialogs = (
      <ConfirmAction
        open
        title={copy.title}
        body={
          <div className="tw:flex tw:flex-col tw:gap-2">
            {copy.lines.map((line) => (
              <p key={line} className="tw:m-0">
                {line}
              </p>
            ))}
          </div>
        }
        confirmLabel="Approve"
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
