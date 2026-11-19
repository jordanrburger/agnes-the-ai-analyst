import { pluralize } from '../../patterns/pluralize'
import type { DirectorySourceRemoved, ImportPlan } from './api'

export const LISTED_IN_SENTENCE = 3

export function namedPeople(emails: readonly string[], total: number, limit: number): string {
  const shown = emails.slice(0, limit)
  const rest = total - shown.length
  if (shown.length === 0) return ''
  const names = shown.join(', ')
  return rest > 0 ? `${names} and ${pluralize(rest, 'more person', 'more people')}` : names
}

export function planCounts(plan: ImportPlan): string {
  const { added, changed, removed, unchanged } = plan.summary
  return [
    `${pluralize(added, 'person', 'people')} added`,
    `${changed} changed`,
    `${removed} removed`,
    `${unchanged} unchanged`,
  ].join(', ')
}

export function importOutcome(plan: ImportPlan): string {
  if (plan.no_change) return `${plan.source} already held exactly this. Nothing changed.`
  return `Imported ${plan.source}: ${planCounts(plan)}.`
}

export function revertOutcome(plan: ImportPlan): string {
  if (plan.no_change) return `${plan.source} already held exactly this. Nothing changed.`
  return `Reverted ${plan.source}: ${planCounts(plan)}.`
}

export function removalOutcome(result: DirectorySourceRemoved): string {
  if (result.removed_count === 0) return `Removed ${result.source}. It held nobody.`
  return `Removed ${result.source}. ${pluralize(result.removed_count, 'person', 'people')} left the directory: ${namedPeople(result.removed_emails, result.removed_count, LISTED_IN_SENTENCE)}.`
}
