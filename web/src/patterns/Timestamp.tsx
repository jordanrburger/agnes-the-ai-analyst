import { Tooltip, TooltipProvider } from '@keboola/design'
import { useState } from 'react'
import { flushSync } from 'react-dom'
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
  const [pointerLeft, setPointerLeft] = useState(false)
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
      <Tooltip
        tooltip={exact}
        placement="top"
        variant="action"
        className="timestamp-tooltip"
        forceHide={pointerLeft}
      >
        <time
          className="timestamp"
          dateTime={date.toISOString()}
          tabIndex={0}
          onPointerEnter={() => setPointerLeft(false)}
          onPointerLeave={() => flushSync(() => setPointerLeft(true))}
          onFocus={() => setPointerLeft(false)}
        >
          {text}
        </time>
      </Tooltip>
    </TooltipProvider>
  )
}
