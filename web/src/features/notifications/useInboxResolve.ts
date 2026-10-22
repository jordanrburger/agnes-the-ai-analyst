import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { RESOLVE_LEAVE_MS } from '../../patterns'
import { toast } from '../../patterns/toast'
import { agentFixApi, refreshAgentData } from '../agent-fixes/actions'
import { failureText } from '../user-memory/format'
import type { NotificationItem } from './api'
import { bodyParts } from './panels/panelFor'
import { UNDO_MS } from './rowActions'
import { isHandled } from './state'

export type AccessDecision = 'approve' | 'decline'
export type InlineKind = 'access' | 'answer' | 'retry_task'

export function inlineKind(item: NotificationItem): InlineKind | null {
  if (isHandled(item) || !item.target_id) return null
  if (item.kind === 'artifact_access_request') return 'access'
  if (item.kind === 'agent_question') return 'answer'
  if (item.kind === 'agent_task_failed') return 'retry_task'
  return null
}

export function requester(item: NotificationItem): string {
  const { event, details } = bodyParts(item.body)
  return /wants access/i.test(event) ? (details[0] ?? '') : ''
}

export function decisionText(item: NotificationItem, decision: AccessDecision): string {
  const who = requester(item) || 'They'
  return decision === 'approve'
    ? `Approved · ${who} can open “${item.title}”`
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
  commit: () => Promise<unknown>
  dismiss: () => void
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
    (id: string, message: string, commit: () => Promise<unknown>) => {
      if (pending.current.has(id)) return
      leave(id)
      const run = () => {
        pending.current.delete(id)
        return commit()
          .then(refresh)
          .catch((error: unknown) => {
            restore(id)
            toast(failureText(error), 'error')
          })
      }
      const timer = setTimeout(() => void run(), UNDO_MS)
      const dismiss = toast(message, 'success', {
        timeout: UNDO_MS,
        action: {
          label: 'Undo',
          onClick: () => {
            const entry = pending.current.get(id)
            if (!entry) return
            clearTimeout(entry.timer)
            pending.current.delete(id)
            restore(id)
          },
        },
      })
      pending.current.set(id, { timer, commit: run, dismiss })
    },
    [leave, refresh, restore],
  )

  useEffect(() => {
    const live = pending.current
    const scheduled = timers.current
    const flush = () => {
      live.forEach((entry) => {
        clearTimeout(entry.timer)
        entry.dismiss()
        void entry.commit()
      })
      live.clear()
    }
    window.addEventListener('pagehide', flush)
    return () => {
      window.removeEventListener('pagehide', flush)
      flush()
      scheduled.forEach(clearTimeout)
    }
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
      defer(item.id, decisionText(item, decision), () => client.decideAccess(requestId, decision))
    },
    [client, defer],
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
      defer(key, `Marked done · ${name}`, () =>
        Promise.all(scheduleIds.map((id) => client.acknowledge(id))),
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
    decide,
    retryTask,
    answer,
    dismissAgent,
  }
}

export type InboxResolve = ReturnType<typeof useInboxResolve>
