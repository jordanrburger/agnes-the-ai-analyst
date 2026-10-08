import type { ShareRequestItem } from './types'

export function shareRowClassName(row: ShareRequestItem, targetId: string): string | undefined {
  return targetId && row.id === targetId ? 'index-row--target index-card--target' : undefined
}
