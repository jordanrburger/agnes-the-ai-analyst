import type { AdminToken, TokenSort } from './types'

const ABSENT = '￿'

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
