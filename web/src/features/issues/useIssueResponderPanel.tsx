import type { ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import type { issuesApi } from './api'
import { DUPLICATE_TARGET_QUERY, IssueResponderPanel } from './IssueResponderPanel'
import type { IssueDetail } from './types'

export function useIssueResponderPanel(
  client: ReturnType<typeof issuesApi>,
  detail: IssueDetail | undefined,
  refresh: () => Promise<unknown>,
  { trackedNotice, onReassigned }: { trackedNotice?: boolean; onReassigned?: () => void } = {},
): ReactNode {
  const queryClient = useQueryClient()
  const fail = (e: Error) => {
    toast(humanError(e), 'error')
    return refresh()
  }
  const resolve = useMutation({
    mutationFn: ({ note, version }: { note: string; version: number }) =>
      client.resolveAssigned(detail!.id, note, version),
    onSuccess: (done) => {
      toast('Resolved #' + (done.number ?? '') + '.', 'success')
      return refresh()
    },
    onError: fail,
  })
  const awaiting = useMutation({
    mutationFn: ({ waiting, version }: { waiting: boolean; version: number }) =>
      client.awaitingReporterAssigned(detail!.id, waiting, version),
    onSuccess: (done, { waiting }) => {
      toast(
        waiting
          ? 'Marked #' + (done.number ?? '') + ' waiting on its reporter.'
          : '#' + (done.number ?? '') + ' is back to open.',
        'success',
      )
      return refresh()
    },
    onError: fail,
  })
  const reassign = useMutation({
    mutationFn: ({ to, reason, version }: { to: string; reason: string; version: number }) =>
      client.reassign(detail!.id, to, reason, version),
    onSuccess: (done) => {
      toast(
        done.relinked_key
          ? 'Sent #' + done.number + ' to support again.'
          : 'Moved #' + done.number + ' to ' + done.responder.name + '.',
        'success',
      )
      onReassigned?.()
      return refresh()
    },
    onError: fail,
  })
  const markDuplicate = useMutation({
    mutationFn: ({ of, reason, version }: { of: string; reason: string; version: number }) =>
      client.markDuplicate(detail!.id, of, reason, version),
    onSuccess: (done) => {
      const left = done.left_out.length
      const original = done.duplicate_of.number
      const tail =
        left > 0 ? ` ${pluralize(left, 'person', 'people')} could not join #${original}.` : ''
      toast(`Marked #${done.number} a duplicate of #${original}.${tail}`, 'success')
      return refresh()
    },
    onError: (e: Error) => {
      void queryClient.invalidateQueries({ queryKey: [DUPLICATE_TARGET_QUERY] })
      return fail(e)
    },
  })
  if (!detail?.triage) return null
  return (
    <IssueResponderPanel
      detail={detail}
      triage={detail.triage}
      onReassign={(to, reason, version) => reassign.mutate({ to, reason, version })}
      reassigning={reassign.isPending}
      onResolve={(note, version) => resolve.mutate({ note, version })}
      resolving={resolve.isPending}
      onMarkDuplicate={(of, reason, version) => markDuplicate.mutate({ of, reason, version })}
      markingDuplicate={markDuplicate.isPending}
      lookupReport={client.detail}
      onAwaitingReporter={(waiting, version) => awaiting.mutate({ waiting, version })}
      awaitingReporterPending={awaiting.isPending}
      trackedNotice={trackedNotice}
    />
  )
}
