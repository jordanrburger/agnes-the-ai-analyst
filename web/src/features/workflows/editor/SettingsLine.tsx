import { formatNumber, formatUsd, pluralize } from '../../../patterns'
import { durationText } from '../../../patterns/moment'
import { isObj } from '../present'
import type { Definition } from '../types'
import { bindingEntries } from './BindingsSection'

import { DEFAULT_MAX_FAILURES } from './defaults'

export { DEFAULT_MAX_FAILURES }

const positive = (value: unknown): value is number => typeof value === 'number' && value > 0

export function limitsSummary(definition: Definition, instance = false): string[] {
  const budget = isObj(definition.budget) ? definition.budget : {}
  const watch = isObj(definition.watch) ? definition.watch : {}
  const limits: string[] = []
  if (positive(budget.usd)) limits.push(`Budget ${formatUsd(budget.usd)}`)
  if (positive(budget.tokens))
    limits.push(`${formatNumber(budget.tokens, { compact: true })} tokens`)
  if (positive(budget.minutes)) limits.push(durationText(budget.minutes * 60_000))
  const failures = positive(watch.max_failures) ? watch.max_failures : DEFAULT_MAX_FAILURES
  const used = bindingEntries(definition).length
  return [
    ...(limits.length > 0 ? limits : ['No budget or time limit']),
    instance ? 'Pauses on a lasting error' : `Pauses after ${pluralize(failures, 'failed run')}`,
    ...(used > 0 ? [pluralize(used, 'used value')] : []),
  ]
}
