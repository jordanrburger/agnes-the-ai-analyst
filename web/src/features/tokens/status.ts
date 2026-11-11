import type { StatusTone } from '../../patterns/statusWords'
import type { TokenStatus } from './types'

export const TOKEN_STATUS: Record<TokenStatus, { tone: StatusTone; label: string }> = {
  active: { tone: 'ready', label: 'Active' },
  expiring: { tone: 'needs-you', label: 'Expiring' },
  expired: { tone: 'stopped', label: 'Expired' },
  revoked: { tone: 'stopped', label: 'Revoked' },
}

const SEVEN_DAYS_MS = 7 * 86_400_000

export function parseDate(s: string | null | undefined): Date | null {
  if (!s) return null
  const d = new Date(String(s).replace(' ', 'T'))
  return isNaN(d.getTime()) ? null : d
}

export function fmtAbs(s: string | null | undefined): string {
  return s ? String(s).replace('T', ' ').slice(0, 19) : '—'
}

export function relTime(s: string | null | undefined): string {
  const d = parseDate(s)
  if (!d) return '—'
  const diff = Date.now() - d.getTime()
  const abs = Math.abs(diff)
  const sign = diff < 0 ? 'in ' : ''
  const suf = diff >= 0 ? ' ago' : ''
  const min = 60_000
  const hr = 3_600_000
  const day = 86_400_000
  if (abs < min) return sign + 'just now'
  if (abs < hr) return sign + Math.floor(abs / min) + 'm' + suf
  if (abs < day) return sign + Math.floor(abs / hr) + 'h' + suf
  const days = Math.floor(abs / day)
  if (days === 1) return sign + '1 day' + suf
  if (days < 60) return sign + days + ' days' + suf
  const months = Math.floor(days / 30)
  if (months < 24) return sign + months + 'mo' + suf
  return sign + Math.floor(days / 365) + 'y' + suf
}

export function initialsFor(email: string | null | undefined): string {
  if (!email) return '??'
  const clean = String(email).trim()
  if (clean.includes('@')) {
    const local = clean.split('@')[0] ?? ''
    if (local.includes('.')) {
      const parts = local.split('.').filter(Boolean)
      const first = parts[0] ?? ''
      const second = parts[1] ?? ''
      return ((first[0] || '') + (second[0] || first[1] || '')).toUpperCase()
    }
    return ((local[0] || '') + (local[1] || '')).toUpperCase()
  }
  return clean.slice(0, 2).toUpperCase()
}

export function computeStatus(
  t: { revoked_at: string | null; expires_at: string | null },
  now: number,
): TokenStatus {
  if (t.revoked_at) return 'revoked'
  const exp = parseDate(t.expires_at)
  if (exp && exp.getTime() < now) return 'expired'
  if (exp && exp.getTime() - now < SEVEN_DAYS_MS) return 'expiring'
  return 'active'
}

export function rowStatusClass(status: TokenStatus): string | undefined {
  if (status === 'revoked') return 'is-revoked'
  if (status === 'expired') return 'is-expired'
  return undefined
}

export function statusTooltip(
  t: { revoked_at: string | null; expires_at: string | null },
  status: TokenStatus,
): string {
  if (status === 'revoked') return t.revoked_at ? 'Revoked ' + relTime(t.revoked_at) : 'Revoked'
  if (status === 'expired') return t.expires_at ? 'Expired ' + relTime(t.expires_at) : 'Expired'
  if (status === 'expiring')
    return t.expires_at ? 'Expires ' + relTime(t.expires_at) : 'Expiring soon'
  return t.expires_at ? 'Active, expires ' + relTime(t.expires_at) : 'Active'
}
