import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import { RESOLVE_LEAVE_MS } from '../../patterns'
import { toast } from '../../patterns/toast'
import { agentFixApi, refreshAgentData } from '../agent-fixes/actions'
import type { AccessRequestItem } from '../artifact-detail/api'
import { approveRefusal, blockedWarning } from '../artifact-detail/requestOutcome'
import { ACCESS_REQUEST_CLOSED, decideArtifactAccess } from '../artifact-access/api'
import { decisionsApi } from '../decisions/api'
import { failureText } from '../user-memory/format'
import type { NotificationItem } from './api'
import { bodyParts } from './panels/panelFor'
import { UNDO_MS } from './rowActions'
import { isHandled } from './state'

export type AccessDecision = 'approve' | 'decline'
export const requestOutcomeKey = (requestId: string | null | undefined) =>
  ['artifact-access-requests', 'outcome', requestId ?? ''] as const
const CONNECTION_ACCESS = 'connection_access_request'
export type InlineKind = 'access' | 'answer' | 'retry_task' | 'confirm'

export function inlineKind(item: NotificationItem): InlineKind | null {
  if (isHandled(item) || !item.target_id) return null
  if (item.kind === 'artifact_access_request') return 'access'
  if (item.kind === CONNECTION_ACCESS) return 'access'
  if (item.kind === 'agent_question') return 'answer'
  if (item.kind === 'agent_task_failed') return 'retry_task'
  if (item.kind === 'decision_confirmation_requested' && item.target_type === 'company_decision')
    return 'confirm'
  return null
}

export function decidedOnlyHere(item: NotificationItem): boolean {
  return item.kind === CONNECTION_ACCESS
}

export function requester(item: NotificationItem): string {
  const { event, details } = bodyParts(item.body)
  return /wants access/i.test(event) ? (details[0] ?? '') : ''
}

export function decisionText(item: NotificationItem, decision: AccessDecision): string {
  const who = requester(item) || 'They'
  const granted = item.kind === CONNECTION_ACCESS ? 'can connect' : 'can open'
  return decision === 'approve'
    ? `Approved · ${who} ${granted} “${item.title}”`
    : `Declined · ${who} does not get “${item.title}”`
}

type SetUpdate = (update: (current: ReadonlySet<string>) => ReadonlySet<string>) => void

function edit(set: SetUpdate, id: string, on: boolean) {
  set((current) => {
    if (current.has(id) === on) return current
    const next = new Set(current)
    if (on) next.add(id)
    else next.delete(id)
    return next
  })
}

interface Pending {
  timer: ReturnType<typeof setTimeout>
  leave: () => void
}

type Commit = (options: { keepalive?: boolean }) => Promise<unknown>

export interface ApprovalState {
  refusal?: string
  warning?: string
  failed?: boolean
  checking?: boolean
}

const CHECKING_REQUEST = 'Checking whether this request can be approved…'
const CHECK_FAILED = "Couldn't check whether this request can be approved. Try again."
const REQUEST_GONE = 'This request is no longer open.'
const NOT_YOURS = 'Only someone who can share this artifact can approve it.'

export function approvalState(
  rows: AccessRequestItem[] | undefined,
  failed: boolean,
  requestId: string | null | undefined,
): ApprovalState {
  if (failed) return { refusal: CHECK_FAILED, failed }
  if (!rows) return { refusal: CHECKING_REQUEST, checking: true }
  const row = rows.find((r) => r.id === requestId)
  if (rows.some((r) => r.data_outcome === undefined)) return {}
  if (!row) return { refusal: REQUEST_GONE }
  if (row.data_outcome === null) return { refusal: NOT_YOURS }
  return { refusal: approveRefusal(row), warning: blockedWarning(row) }
}

export interface InboxResolveOptions {
  api: ApiClient
  onFocusNext?: (id: string) => void
}

export function useInboxResolve({ api, onFocusNext }: InboxResolveOptions) {
  const client = useMemo(() => agentFixApi(api), [api])
  const queryClient = useQueryClient()
  const [leaving, setLeaving] = useState<ReadonlySet<string>>(new Set())
  const [gone, setGone] = useState<ReadonlySet<string>>(new Set())
  const [answering, setAnswering] = useState<string | null>(null)
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set())
  const pending = useRef(new Map<string, Pending>())
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>())

  const leave = useCallback(
    (id: string) => {
      onFocusNext?.(id)
      edit(setLeaving, id, true)
      clearTimeout(timers.current.get(id))
      const timer = setTimeout(() => {
        timers.current.delete(id)
        edit(setGone, id, true)
      }, RESOLVE_LEAVE_MS)
      timers.current.set(id, timer)
    },
    [onFocusNext],
  )

  const restore = useCallback((id: string) => {
    clearTimeout(timers.current.get(id))
    timers.current.delete(id)
    edit(setLeaving, id, false)
    edit(setGone, id, false)
  }, [])

  const refresh = useCallback(() => void refreshAgentData(queryClient), [queryClient])

  const defer = useCallback(
    (id: string, message: string, commit: Commit, kind: 'success' | 'info' = 'success') => {
      if (pending.current.has(id)) return
      leave(id)
      const live = pending.current
      const settle = () => {
        const entry = live.get(id)
        if (!entry) return false
        clearTimeout(entry.timer)
        window.removeEventListener('pagehide', entry.leave)
        live.delete(id)
        return true
      }
      const run = (options: { keepalive?: boolean } = {}) => {
        if (!settle()) return
        void commit(options)
          .then(refresh)
          .catch((error: unknown) => {
            restore(id)
            toast(
              apiErrorCode(error) === 'audience_exceeded' ? humanError(error) : failureText(error),
              'error',
            )
          })
      }
      const dismiss = toast(message, kind, {
        timeout: UNDO_MS,
        action: {
          label: 'Undo',
          onClick: () => {
            if (settle()) restore(id)
          },
        },
      })
      const onLeave = () => {
        dismiss()
        run({ keepalive: true })
      }
      const timer = setTimeout(() => {
        if (kind === 'info') dismiss()
        run()
      }, UNDO_MS)
      window.addEventListener('pagehide', onLeave)
      live.set(id, { timer, leave: onLeave })
    },
    [leave, refresh, restore],
  )

  useEffect(() => {
    const scheduled = timers.current
    return () => scheduled.forEach(clearTimeout)
  }, [])

  const immediate = useCallback(
    async (id: string, work: () => Promise<string>) => {
      edit(setBusy, id, true)
      try {
        const message = await work()
        leave(id)
        toast(message, 'success')
        refresh()
        return true
      } catch (error) {
        toast(failureText(error), 'error')
        return false
      } finally {
        edit(setBusy, id, false)
      }
    },
    [leave, refresh],
  )

  const decide = useCallback(
    (item: NotificationItem, decision: AccessDecision) => {
      const requestId = item.target_id
      if (!requestId) return
      if (item.kind === CONNECTION_ACCESS) {
        defer(item.id, decisionText(item, decision), (options) =>
          client.decideConnectionAccess(requestId, decision, options),
        )
        return
      }
      const known = queryClient.getQueryState<AccessRequestItem[]>(requestOutcomeKey(requestId))
      const refusal =
        decision === 'approve'
          ? approvalState(known?.data, known?.status === 'error', requestId).refusal
          : undefined
      if (refusal) {
        toast.info(refusal)
        return
      }
      const pending = decision === 'approve' ? 'Approval' : 'Decline'
      defer(
        item.id,
        `${pending} queued for “${item.title}”`,
        async (options) => {
          const result = await decideArtifactAccess(api, requestId, decision, options)
          switch (result?.status) {
            case 'approved':
              toast.success(decisionText(item, 'approve'))
              break
            case 'declined':
              toast.success(decisionText(item, 'decline'))
              break
            case 'resolved':
              toast.info(`${requester(item) || 'They'} already had access to “${item.title}”.`)
              break
            case 'pending':
              throw new Error('This request is still waiting for a decision.')
            default:
              toast.info(ACCESS_REQUEST_CLOSED)
          }
        },
        'info',
      )
    },
    [api, client, defer, queryClient],
  )

  const confirmDecision = useCallback(
    (item: NotificationItem) => {
      const decisionId = item.target_id
      if (!decisionId) return
      defer(item.id, 'Confirmed · agents follow this decision now', async (options) => {
        await decisionsApi(api).confirm(decisionId, options)
        await queryClient.invalidateQueries({ queryKey: ['decisions'] })
      })
    },
    [api, defer, queryClient],
  )

  const retryTask = useCallback(
    (item: NotificationItem) => {
      const taskId = item.target_id
      if (!taskId) return
      void immediate(item.id, async () => {
        await client.retryTask(taskId)
        return 'Trying the task again'
      })
    },
    [client, immediate],
  )

  const answer = useCallback(
    (item: NotificationItem, text: string) => {
      const questionId = item.target_id
      if (!questionId) return
      void immediate(item.id, async () => {
        const out = await client.answerQuestion(questionId, text)
        if (out.status === 'ignored') return 'Someone already answered this question'
        if (out.status === 'late')
          return 'Answer sent · the question had expired, so the owner sees it'
        return 'Answer sent · the agent carries on'
      }).then((sent) => {
        if (sent) setAnswering(null)
      })
    },
    [client, immediate],
  )

  const dismissAgent = useCallback(
    (key: string, name: string, scheduleIds: string[]) => {
      if (scheduleIds.length === 0) return
      defer(key, `Marked done · ${name}`, (options) =>
        Promise.all(scheduleIds.map((id) => client.acknowledge(id, options))),
      )
    },
    [client, defer],
  )

  return {
    leaving,
    gone,
    busy,
    answering,
    setAnswering,
    leave,
    restore,
    decide,
    confirmDecision,
    retryTask,
    answer,
    dismissAgent,
  }
}

export type InboxResolve = ReturnType<typeof useInboxResolve>
