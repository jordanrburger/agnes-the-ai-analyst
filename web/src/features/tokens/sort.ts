import type { AdminToken, TokenSort } from './types'

// An absent date is the FAR end of both sort directions, not the empty
// string that would otherwise sort first — "expiring soonest" must not lead
// with the tokens that never expire, and "recently used" must not lead with
// the ones never used. U+FFFF sorts after every real ISO timestamp or email.
const ABSENT = '￿'

/** `sortItems`, ported verbatim (`admin_tokens.html`'s inline script): both
    never-cases pin to the bottom whichever direction is chosen, so the
    answer to "what needs attention?" is always at the top. */
export function sortTokens(items: AdminToken[], sort: TokenSort): AdminToken[] {
  const { key, dir } = sort
  const mul = dir === 'asc' ? 1 : -1
  const val = (t: AdminToken): string => (t[key] as string | null | undefined) || ABSENT
  return [...items].sort((a, b) => {
    const va = val(a)
    const vb = val(b)
    if (va === ABSENT && vb === ABSENT) return 0
    if (va === ABSENT) return 1
    if (vb === ABSENT) return -1
    if (va < vb) return -1 * mul
    if (va > vb) return 1 * mul
    return 0
  })
}
