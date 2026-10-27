import { Tooltip, TooltipProvider } from '@keboola/design'
import { formatExact, formatTimestamp, parseTimestamp, type TimestampInput } from './timeFormat'

export interface TimestampProps {
  value: TimestampInput
  mode?: 'auto' | 'absolute' | 'relative'
  dateOnly?: boolean
  now?: Date
  empty?: string
  label?: string
  focusable?: boolean
}

export function Timestamp({
  value,
  mode = 'auto',
  dateOnly,
  now,
  empty = '—',
  label,
  focusable = true,
}: TimestampProps) {
  const date = parseTimestamp(value)
  if (!date) return <span className="timestamp timestamp--empty">{empty}</span>
  const text = label ?? formatTimestamp(value, { mode, dateOnly, now })
  const exact = formatExact(value, { dateOnly })
  if (!focusable)
    return (
      <time className="timestamp" dateTime={date.toISOString()} title={exact}>
        {text}
      </time>
    )
  return (
    <TooltipProvider>
      <Tooltip tooltip={exact} placement="top" variant="action">
        <time className="timestamp" dateTime={date.toISOString()} tabIndex={0}>
          {text}
        </time>
      </Tooltip>
    </TooltipProvider>
  )
}
