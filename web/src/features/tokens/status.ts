import type { TokenStatus } from './types'

/** Ported verbatim from `admin_tokens.html`'s inline script — same constant,
    same branch order (revoked > expired > expiring(<7d) > active). */
const SEVEN_DAYS_MS = 7 * 86_400_000
export { SEVEN_DAYS_MS }

/** `parseDate` — a DuckDB-style `"YYYY-MM-DD HH:MM:SS"` string round-trips
    through `Date` once the space becomes a `T`; an unparsable value (or a
    missing one) is `null`, never `Invalid Date`. */
export function parseDate(s: string | null | undefined): Date | null {
  if (!s) return null
  const d = new Date(String(s).replace(' ', 'T'))
  return isNaN(d.getTime()) ? null : d
}

/** `fmtAbs` — the absolute timestamp shown in a tooltip title. */
export function fmtAbs(s: string | null | undefined): string {
  return s ? String(s).replace('T', ' ').slice(0, 19) : '—'
}

/** `relTime` — directional ("in "/"ago") relative time, same thresholds as
    the legacy helper: <1min "just now", <1hr minutes, <1day hours, <60days
    days, <24mo months, else years. */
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

/** `initialsFor` — the avatar's two letters: `first.last@` splits on the dot,
    a plain local part takes its first two characters, a bare non-email
    string its first two as-is. */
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

/** `computeStatus` — revoked wins outright; otherwise expired if the expiry
    is in the past, expiring if within the next 7 days, else active. A token
    with no `expires_at` is always active (never expiring/expired). */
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

/** `rowStatusClass` — the whole-row/whole-card tint class, matching the
    legacy `.token-card.is-revoked`/`.is-expired` (`admin_tokens.html`'s
    `card.className` assignment): revoked and expired both sink the row,
    only revoked also strikes through the name/owner (see
    `admin_tokens.css`). Active/expiring rows carry no extra class. */
export function rowStatusClass(status: TokenStatus): string | undefined {
  if (status === 'revoked') return 'is-revoked'
  if (status === 'expired') return 'is-expired'
  return undefined
}

/** `statusTooltip` — the title text shown over the status pill. */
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
