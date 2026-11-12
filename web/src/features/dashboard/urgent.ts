import { useCallback, useEffect, useState } from 'react'
import { clock, toDate } from '../../patterns'
import type { DayItem } from './dayModel'
import type { HomeSection } from './homeLayout'

export interface MovedUp {
  section: HomeSection
  reason: string
}

export interface UrgentDay {
  day: string
  moved: MovedUp[]
  kept: boolean
}

const SOON_MS = 30 * 60_000
const MEETING_MS = 30 * 60_000

export const dayStamp = (now: Date) =>
  `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`

export function urgentSections({
  needs,
  meetings,
  now,
}: {
  needs: DayItem[]
  meetings: DayItem[]
  now: Date
}): MovedUp[] {
  const out: MovedUp[] = []
  const failed = needs.find((item) => item.kind === 'agent' && item.urgent && item.agent.failed)
  const blocked = needs.find((item) => item.kind === 'agent' && item.urgent)
  const broken = needs.find((item) => item.kind === 'signal' && item.signal.severity === 'error')
  if (failed) out.push({ section: 'needs', reason: `your agent ${failed.title} failed` })
  else if (blocked) out.push({ section: 'needs', reason: `your agent ${blocked.title} is blocked` })
  else if (broken)
    out.push({ section: 'needs', reason: `an admin check needs fixing: ${broken.title}` })
  const at = now.getTime()
  const soon = meetings.find((item) => {
    if (item.kind !== 'meeting' || item.allDay) return false
    const start = Date.parse(item.start)
    const end = Date.parse(item.end ?? '') || start + MEETING_MS
    return start - at <= SOON_MS && end > at
  })
  if (soon && soon.kind === 'meeting') {
    const start = toDate(soon.start)!
    const reason =
      start.getTime() <= at ? `${soon.title} is on now` : `${soon.title} starts at ${clock(start)}`
    out.push({ section: 'today', reason })
  }
  return out
}

export const movedSentence = (section: string, reason: string, editing = false) =>
  editing
    ? `Today ${section} goes above your usual order because ${reason}. Here it stays where you put it.`
    : `${section} is above your usual order because ${reason}.`

export function movedOrder(order: HomeSection[], moved: MovedUp[]): HomeSection[] {
  const first = moved.map((m) => m.section).filter((key) => order.includes(key))
  return [...first, ...order.filter((key) => !first.includes(key))]
}

const storeKey = (userId: string) => `agnes.home.urgent.${userId || 'me'}`

function readDay(userId: string, day: string): UrgentDay {
  try {
    const parsed = JSON.parse(localStorage.getItem(storeKey(userId)) ?? 'null') as UrgentDay | null
    if (parsed && parsed.day === day && Array.isArray(parsed.moved))
      return { day, moved: parsed.moved, kept: parsed.kept === true }
  } catch {
    return { day, moved: [], kept: false }
  }
  return { day, moved: [], kept: false }
}

function writeDay(userId: string, value: UrgentDay) {
  try {
    localStorage.setItem(storeKey(userId), JSON.stringify(value))
  } catch {
    return
  }
}

export function mergeMoved(known: MovedUp[], found: MovedUp[]): MovedUp[] {
  const fresh = found.filter((f) => !known.some((k) => k.section === f.section))
  return fresh.length ? [...known, ...fresh] : known
}

export function useUrgentDay(userId: string, found: MovedUp[], now: Date) {
  const day = dayStamp(now)
  const [state, setState] = useState(() => readDay(userId, day))
  const current = state.day === day ? state : readDay(userId, day)
  const signature = JSON.stringify(found)
  useEffect(() => {
    const seen = JSON.parse(signature) as MovedUp[]
    setState((prev) => {
      const base = prev.day === day ? prev : readDay(userId, day)
      const moved = mergeMoved(base.moved, seen)
      if (moved === base.moved && base === prev) return prev
      const next = { ...base, moved }
      writeDay(userId, next)
      return next
    })
  }, [signature, day, userId])
  const setKept = useCallback(
    (kept: boolean) =>
      setState((prev) => {
        const next = { ...(prev.day === day ? prev : readDay(userId, day)), kept }
        writeDay(userId, next)
        return next
      }),
    [day, userId],
  )
  const live = current.moved.flatMap((m) => found.filter((f) => f.section === m.section))
  return { moved: current.kept ? [] : live, all: live, setKept }
}
