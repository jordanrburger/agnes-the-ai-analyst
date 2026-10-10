import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'

export type BadgeColor = ComponentProps<typeof Badge>['color']

export const STATE_COLOR: Record<string, BadgeColor> = {
  active: 'green-inverse',
  frozen: 'blue-inverse',
  settled: 'green-inverse',
  signed: 'amber-inverse',
  reserved: 'amber-inverse',
  released: 'gray-inverse',
  refused: 'red',
  promoted: 'green-inverse',
  observed: 'gray-inverse',
  blocked: 'red',
  provisioning: 'amber-inverse',
  provisioning_failed: 'red',
  failed: 'red',
  expired: 'gray-inverse',
  revoked: 'red',
}

export function StatusBadge({ value }: { value: string }) {
  return <Badge color={STATE_COLOR[value] ?? 'gray-inverse'}>{value}</Badge>
}

export const MUTED = 'tw:text-muted-foreground'

export function Dash() {
  return <span className={MUTED}>—</span>
}
