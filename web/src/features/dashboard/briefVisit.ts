import { useEffect, useState } from 'react'
import { briefWindow } from './morningBrief'

export interface StoredVisit {
  day?: string
  lastLooked?: string
}

export const visitKey = (userId: string) => `agnes.home.visit.${userId || 'me'}`

export function dayKey(at: Date): string {
  const month = String(at.getMonth() + 1).padStart(2, '0')
  const day = String(at.getDate()).padStart(2, '0')
  return `${at.getFullYear()}-${month}-${day}`
}

export function readVisit(userId: string): StoredVisit {
  try {
    const raw = window.localStorage.getItem(visitKey(userId))
    const parsed: unknown = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? (parsed as StoredVisit) : {}
  } catch {
    return {}
  }
}

function writeVisit(userId: string, visit: StoredVisit) {
  try {
    window.localStorage.setItem(visitKey(userId), JSON.stringify(visit))
  } catch {
    return
  }
}

export interface BriefVisit {
  first: boolean
  since: Date
}

export function briefVisit(stored: StoredVisit, now: Date = new Date()): BriefVisit {
  return {
    first: stored.day !== dayKey(now),
    since: briefWindow(stored.lastLooked, now),
  }
}

export function useBriefVisit(userId: string, settled = true) {
  const [visit] = useState(() => briefVisit(readVisit(userId)))
  const [dismissed, setDismissed] = useState(false)
  useEffect(() => {
    if (!settled) return
    const now = new Date()
    writeVisit(userId, { day: dayKey(now), lastLooked: now.toISOString() })
  }, [userId, settled])
  return {
    open: visit.first && !dismissed,
    since: visit.since,
    dismiss: () => setDismissed(true),
  }
}
