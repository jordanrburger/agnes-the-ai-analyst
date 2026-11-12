import type { AuthoringSuggestion, SuggestionStatus } from './types'

const HANDLED: SuggestionStatus[] = ['approved', 'rejected']

export async function locateHandledStatus(
  list: (status: SuggestionStatus) => Promise<AuthoringSuggestion[]>,
  id: string,
): Promise<SuggestionStatus | null> {
  for (const status of HANDLED) {
    const rows = await list(status)
    if (rows.some((row) => row.id === id)) return status
  }
  return null
}

export function suggestionRowClassName(
  row: AuthoringSuggestion,
  targetId: string,
): string | undefined {
  return targetId && row.id === targetId ? 'index-row--target index-card--target' : undefined
}
