import { useEffect, useMemo, useState } from 'react'
import type { SpendPeriod } from '../api/overview'

const SCALE = 6
const DECIMAL = /^(\d+)(?:\.(\d{1,6}))?$/
const PERIOD_DAYS = 30

export function usdUnits(usd: string | null | undefined): bigint | null {
  const match = typeof usd === 'string' ? DECIMAL.exec(usd.trim()) : null
  if (!match) return null
  return BigInt(match[1] + (match[2] ?? '').padEnd(SCALE, '0'))
}

function shiftDay(day: string, days: number): string {
  const date = new Date(`${day}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}

export function lastDayOf(until: string): string {
  return shiftDay(until, -1)
}

export function defaultSpendPeriod(now: Date = new Date()): SpendPeriod {
  const until = shiftDay(now.toISOString().slice(0, 10), 1)
  return { since: shiftDay(until, -PERIOD_DAYS), until }
}

function utcDay(now: Date): string {
  return now.toISOString().slice(0, 10)
}

function msToNextUtcDay(now: Date): number {
  return Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1) - now.getTime()
}

export function useSpendPeriod(): SpendPeriod {
  const [day, setDay] = useState(() => utcDay(new Date()))
  useEffect(() => {
    const timer = setTimeout(() => setDay(utcDay(new Date())), msToNextUtcDay(new Date()))
    return () => clearTimeout(timer)
  }, [day])
  const today = utcDay(new Date())
  const current = today > day ? today : day
  return useMemo(() => defaultSpendPeriod(new Date(`${current}T00:00:00Z`)), [current])
}

export function periodText(since: string, until: string): string {
  return `${since} to ${lastDayOf(until)}`
}

export function filteredPurchasesHref(params: [string, string][]): string {
  return `/wallet/purchases?${new URLSearchParams(params).toString()}`
}

export function changeText(changePct: string | null): string {
  if (changePct === null) return 'Unknown (no spend in the previous period)'
  return changePct.startsWith('-') ? `${changePct}%` : `+${changePct}%`
}
