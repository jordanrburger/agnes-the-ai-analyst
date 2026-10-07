import { Badge } from '@keboola/design'

type BadgeColor = 'green-inverse' | 'blue-inverse' | 'amber-inverse' | 'red' | 'gray-inverse'

export type StatusTone = 'success' | 'danger' | 'info' | 'warn' | 'muted'

const TONE_COLOR: Record<StatusTone, BadgeColor> = {
  success: 'green-inverse',
  danger: 'red',
  info: 'blue-inverse',
  warn: 'amber-inverse',
  muted: 'gray-inverse',
}

const RUN_STATUS_TONE: Record<string, StatusTone> = {
  succeeded: 'success',
  failed: 'danger',
  running: 'info',
  queued: 'info',
  needs_input: 'warn',
  needs_attention: 'warn',
  cancelled: 'muted',
  expired: 'warn',
}

export function runStatusTone(status: string): StatusTone {
  return RUN_STATUS_TONE[status] ?? 'muted'
}

export function StatusBadge({ tone, children }: { tone: StatusTone; children: string }) {
  return (
    <Badge variant="pill" color={TONE_COLOR[tone]} data-tone={tone}>
      {children}
    </Badge>
  )
}
