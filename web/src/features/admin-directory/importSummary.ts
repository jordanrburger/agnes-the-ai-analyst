import { pluralize } from '../../patterns/pluralize'
import type { DirectoryImportResult, DirectorySourceRemoved } from './api'

export const LISTED_IN_SENTENCE = 3

export function namedPeople(emails: readonly string[], total: number, limit: number): string {
  const shown = emails.slice(0, limit)
  const rest = total - shown.length
  if (shown.length === 0) return ''
  const names = shown.join(', ')
  return rest > 0 ? `${names} and ${pluralize(rest, 'more person', 'more people')}` : names
}

export function importOutcome(result: DirectoryImportResult): string {
  const parts = [
    `${pluralize(result.added_count, 'person', 'people')} added`,
    `${result.removed_count} removed${
      result.removed_count > 0
        ? ` (${namedPeople(result.removed_emails, result.removed_count, LISTED_IN_SENTENCE)})`
        : ''
    }`,
    `${result.kept_count} kept`,
  ]
  const unmatched =
    result.unmatched_count > 0
      ? ` ${pluralize(result.unmatched_count, 'person', 'people')} without an account.`
      : ''
  return `Imported ${result.source}: ${parts.join(', ')}.${unmatched}`
}

export function removalOutcome(result: DirectorySourceRemoved): string {
  if (result.removed_count === 0) return `Removed ${result.source}. It held nobody.`
  return `Removed ${result.source}. ${pluralize(result.removed_count, 'person', 'people')} left the directory: ${namedPeople(result.removed_emails, result.removed_count, LISTED_IN_SENTENCE)}.`
}
