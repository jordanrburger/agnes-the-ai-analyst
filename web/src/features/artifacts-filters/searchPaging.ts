import { pluralWord } from '../../patterns/pluralize'

export const SEARCH_VISIBLE = 5

export function collapsedRows<T>(rows: readonly T[]): T[] {
  return rows.slice(0, SEARCH_VISIBLE)
}

export function moreResultsLabel(loaded: number): string | null {
  const hidden = loaded - SEARCH_VISIBLE
  if (hidden <= 0) return null
  return `Show ${hidden} more ${pluralWord(hidden, 'result')}`
}

export function expandedCount(loaded: number, step: number): number {
  return Math.max(loaded, step)
}

export function collapsesSearch(
  searchMode: boolean,
  expanded: boolean,
  mergedAppRows: number,
): boolean {
  return searchMode && !expanded && mergedAppRows === 0
}
