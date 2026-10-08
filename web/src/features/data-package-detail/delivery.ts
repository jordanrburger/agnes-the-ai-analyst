import type { OverviewDelivery, OverviewShare } from './types'

export type DeliveryLineKind = 'none' | 'auto' | 'ok' | 'stale'

export interface DeliveryLine {
  kind: DeliveryLineKind
  text: string
  href?: string
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

export function deliveryLines(
  sharing: OverviewShare[],
  delivery: OverviewDelivery,
): DeliveryLine[] {
  const autoCount = sharing.filter((s) => s.requirement === 'required').length
  const lines: DeliveryLine[] = []

  if (!sharing.length) {
    lines.push({ kind: 'none', text: 'Nothing is delivered — share it with a group first.' })
  } else if (delivery.nothing_to_deliver) {
    // Nothing in this package has ever synced, so there is nothing on the
    // server for anyone to pull. Reporting "not yet delivered" here blamed
    // the analyst for the server's state; the fix the admin needs is on the
    // source, not on the person.
    lines.push({
      kind: 'stale',
      text: 'Nothing to deliver yet — no table in this package has ever synced. Grants are in place; the data is not.',
    })
    lines.push({ kind: 'none', text: 'Check the sync →', href: '/admin/sync' })
  } else if (delivery.withheld) {
    // A lifecycle status overrides the grant arithmetic. `draft` is hidden
    // from analysts and `coming-soon` is undeliverable (both enforced in
    // app/services/stack_resolver.py), so reporting "N people get this
    // automatically" here would restate the exact claim that gate exists to
    // stop. Say what the grants WOULD do, and why they currently do not.
    if (delivery.withheld === 'hidden') {
      lines.push({
        kind: 'stale',
        text: 'Status is draft — this reaches nobody. It is hidden from every analyst Library and no table in it is delivered.',
      })
    } else {
      lines.push({
        kind: 'stale',
        text: 'Status is coming soon — visible in the Library, but not delivered. No local copy is downloaded.',
      })
    }
    const would = delivery.auto_people + delivery.optional_only
    if (would) {
      lines.push({
        kind: 'none',
        text: `${plural(would, 'person is', 'people are')} already granted it, and will receive it as soon as the status changes.`,
      })
    }
  } else {
    if (delivery.auto_people) {
      lines.push({
        kind: 'auto',
        text: `${plural(delivery.auto_people, 'person gets', 'people get')} this automatically.`,
      })
      lines.push({
        kind: 'ok',
        text: `${plural(delivery.pulled, 'has', 'have')} it on their machine (pulled in the last ${delivery.cutoff_days} days).`,
      })
      if (delivery.stale) {
        lines.push({
          kind: 'stale',
          text: `${plural(delivery.stale, 'has', 'have')} not pulled since — shared, not yet delivered.`,
        })
      }
    } else {
      lines.push({
        kind: 'none',
        text: 'Nobody gets this automatically — every grant here is optional.',
      })
    }
    if (delivery.optional_only) {
      lines.push({
        kind: 'none',
        text: `${delivery.optional_only} more can add it themselves from their Library.`,
      })
    }
    // Stated only when there is a mix; on an all-automatic package the two
    // lines above already say it.
    if (autoCount && autoCount !== sharing.length) {
      lines.push({
        kind: 'none',
        text: `${autoCount} of ${sharing.length} groups have it automatically.`,
      })
    }
  }
  return lines
}
