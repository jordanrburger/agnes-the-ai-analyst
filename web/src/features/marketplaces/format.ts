import type { Marketplace } from './types'

export function fmtDate(s: string | null | undefined): string {
  if (!s) return '—'
  try {
    return new Date(s).toLocaleString() || '—'
  } catch {
    return s
  }
}

export function fmtDay(s: string | null | undefined): string {
  if (!s) return '—'
  try {
    return new Date(s).toLocaleDateString(undefined, { timeZone: 'UTC' }) || '—'
  } catch {
    return s
  }
}

export function dateInputValue(s: string | null | undefined): string {
  if (!s) return ''
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? '' : d.toISOString().slice(0, 10)
}

export function shortSha(s: string | null | undefined): string {
  return s ? s.slice(0, 7) : '—'
}

export function shortRef(r: string | null | undefined): string {
  return r && /^[0-9a-f]{40}$/i.test(r) ? r.slice(0, 7) : r || ''
}

export function nextNightlySync(): string {
  const now = new Date()
  const next = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 3, 0, 0),
  )
  if (next <= now) next.setUTCDate(next.getUTCDate() + 1)
  return new Date(next.toISOString()).toLocaleString()
}

export interface SyncScheduleFacts {
  syncable: boolean
  cadence: string
  next: string | null
  status: string
}

export function syncScheduleFacts(m: Marketplace | null | undefined): SyncScheduleFacts {
  if (m?.is_builtin) {
    return { syncable: false, cadence: 'None — bundled content', next: null, status: '' }
  }
  const status =
    !m || !m.last_synced_at
      ? 'Never synced yet.'
      : m.last_error
        ? `Last attempt ${fmtDate(m.last_synced_at)} failed.`
        : `Last synced ${fmtDate(m.last_synced_at)}.`
  return {
    syncable: true,
    cadence: 'Daily at 03:00 UTC',
    next: nextNightlySync(),
    status,
  }
}

export function safeHttpUrl(href: string | null | undefined): string | null {
  if (!href) return null
  try {
    const url = new URL(href)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null
  } catch {
    return null
  }
}

export interface UrlParts {
  name: string
  context: string
}

export function urlParts(href: string | null | undefined): UrlParts | null {
  if (!href) return null
  try {
    const url = new URL(href)
    const segments = url.pathname
      .replace(/\.git\/?$/, '')
      .split('/')
      .filter(Boolean)
    const name = segments.pop()
    if (!name) return { name: url.host, context: '' }
    return { name, context: [url.host, ...segments].join('/') }
  } catch {
    return null
  }
}
