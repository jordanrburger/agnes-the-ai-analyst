import type { ImportHistoryItem } from './api'

export interface RevertTarget {
  source: string
  importId: string
  later: number
}

export function laterApplied(items: readonly ImportHistoryItem[], index: number): number {
  return items
    .slice(0, index)
    .filter((item) => item.status === 'applied' && !item.summary.no_change).length
}
