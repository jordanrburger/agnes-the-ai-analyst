import { useCallback, useEffect, useRef, useState } from 'react'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { scheduleAsks, scheduleFails } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from './model'
import { pluralize } from '../../patterns/pluralize'

export const UNDO_MS = 8000

export interface PendingAck {
  scheduleId: string
  agentId: string
  name: string
  lastAt: string
  doneAt?: number
}

export interface PendingAcks {
  pending: ReadonlyMap<string, PendingAck>
  isHandled: (schedule: ScheduleRow) => boolean
  mark: (schedule: ScheduleRow) => void
  flush: (keepalive?: boolean) => void
}

type ToastFn = (
  text: string,
  kind?: 'success' | 'warning' | 'error' | '',
  options?: { action?: { label: string; onClick: () => void }; timeout?: number },
) => () => void

export function syncAgentsBadge(count: number) {
  const link = document.getElementById('nav-agents')
  if (!link) return
  const spoken = pluralize(count, 'schedule needs you', 'schedules need you')
  let badge = link.querySelector<HTMLElement>('.rail-i-attn')
  if (count <= 0) {
    badge?.remove()
    link.removeAttribute('aria-label')
    return
  }
  if (!badge) {
    badge = document.createElement('span')
    badge.className = 'rail-i-attn'
    badge.setAttribute('aria-hidden', 'true')
    link.appendChild(badge)
  }
  badge.textContent = count < 10 ? String(count) : '9+'
  badge.title = spoken
  link.setAttribute('aria-label', `Agents — ${spoken}`)
}

export function withPending(
  agents: AgentIndexRow[],
  pending: ReadonlyMap<string, PendingAck>,
  schedulesByAgent: ReadonlyMap<string, ScheduleRow[]>,
): AgentIndexRow[] {
  if (pending.size === 0) return agents
  return agents.map((a) => {
    const mine = [...pending.values()].filter((p) => p.agentId === a.id)
    if (mine.length === 0) return a
    const attention = Math.max(0, a.attention - mine.length)
    const ids = new Set(mine.map((p) => p.scheduleId))
    const others = (schedulesByAgent.get(a.id) ?? []).filter((s) => !ids.has(s.id))
    return {
      ...a,
      attention,
      asking: Math.min(a.asking, others.filter(scheduleAsks).length),
      failed: a.failed && others.some(scheduleFails),
    }
  })
}

export function clearAttention(s: ScheduleRow, at: string = new Date().toISOString()): ScheduleRow {
  return {
    ...s,
    attention_count: 0,
    attention_summary: null,
    attention_run_ids: [],
    last_run: s.last_run
      ? { ...s.last_run, acknowledged_at: s.last_run.acknowledged_at ?? at }
      : s.last_run,
  }
}

export function unsettled(
  pending: ReadonlyMap<string, PendingAck>,
  dataAt: number,
): ReadonlyMap<string, PendingAck> {
  if ([...pending.values()].every((a) => a.doneAt === undefined || a.doneAt > dataAt))
    return pending
  return new Map([...pending].filter(([, a]) => a.doneAt === undefined || a.doneAt > dataAt))
}

export function usePendingAcks({
  scheduleClient,
  toast,
  onDone,
  onFailed,
}: {
  scheduleClient: AgentSchedulesApi
  toast: ToastFn
  onDone: (count: number | undefined) => unknown
  onFailed: (ack: PendingAck, error: Error) => unknown
}): PendingAcks {
  const [pending, setPending] = useState<ReadonlyMap<string, PendingAck>>(() => new Map())
  const [sent, setSent] = useState<ReadonlyMap<string, string>>(() => new Map())
  const live = useRef(new Map<string, { ack: PendingAck; timer: number; close: () => void }>())
  const handlers = useRef({ scheduleClient, onDone, onFailed })
  handlers.current = { scheduleClient, onDone, onFailed }

  const drop = useCallback((id: string) => {
    setPending((prev) => {
      if (!prev.has(id)) return prev
      const next = new Map(prev)
      next.delete(id)
      return next
    })
  }, [])

  const send = useCallback(
    (ack: PendingAck, keepalive = false) => {
      const entry = live.current.get(ack.scheduleId)
      if (entry) {
        window.clearTimeout(entry.timer)
        entry.close()
        live.current.delete(ack.scheduleId)
      }
      setSent((prev) => new Map(prev).set(ack.scheduleId, ack.lastAt))
      handlers.current.scheduleClient
        .acknowledgeAttention(ack.scheduleId, { keepalive })
        .then((done) => {
          const doneAt = Date.now()
          setPending((prev) => {
            const mine = prev.get(ack.scheduleId)
            return mine ? new Map(prev).set(ack.scheduleId, { ...mine, doneAt }) : prev
          })
          return handlers.current.onDone(done.count)
        })
        .catch((e: Error) => {
          setSent((prev) => {
            const next = new Map(prev)
            next.delete(ack.scheduleId)
            return next
          })
          return handlers.current.onFailed(ack, e)
        })
        .finally(() => drop(ack.scheduleId))
    },
    [drop],
  )

  const flush = useCallback(
    (keepalive = false) => {
      for (const { ack } of [...live.current.values()]) send(ack, keepalive)
    },
    [send],
  )

  const mark = useCallback(
    (s: ScheduleRow) => {
      if (live.current.has(s.id)) return
      const ack: PendingAck = {
        scheduleId: s.id,
        agentId: s.agent_id,
        name: s.name,
        lastAt: s.attention_summary?.last_at ?? '',
      }
      setPending((prev) => new Map(prev).set(s.id, ack))
      const close = toast(`Marked “${s.name}” as handled.`, 'success', {
        timeout: UNDO_MS,
        action: {
          label: 'Undo',
          onClick: () => {
            const entry = live.current.get(s.id)
            if (!entry) return
            window.clearTimeout(entry.timer)
            live.current.delete(s.id)
            drop(s.id)
          },
        },
      })
      live.current.set(s.id, { ack, close, timer: window.setTimeout(() => send(ack), UNDO_MS) })
    },
    [drop, send, toast],
  )

  useEffect(() => {
    const onHide = () => flush(true)
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flush(true)
    }
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0) return
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
      const link = (e.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
      if (!link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return
      if (new URL(link.href, window.location.href).origin !== window.location.origin) return
      flush(true)
    }
    window.addEventListener('pagehide', onHide)
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('click', onClick)
    return () => {
      window.removeEventListener('pagehide', onHide)
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('click', onClick)
    }
  }, [flush])

  useEffect(() => () => flush(true), [flush])

  const isHandled = useCallback(
    (s: ScheduleRow) =>
      pending.has(s.id) || sent.get(s.id) === (s.attention_summary?.last_at ?? ''),
    [pending, sent],
  )

  return { pending, isHandled, mark, flush }
}
