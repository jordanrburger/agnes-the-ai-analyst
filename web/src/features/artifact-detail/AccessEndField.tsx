import { Badge, Button, DateInput, FormGroup, Label } from '@keboola/design'
import { Calendar } from '@keboola/design/icons'
import { useState } from 'react'
import {
  accessEndedText,
  dayOfEnd,
  endFromDay,
  endedText,
  endsSoon,
  hasEnded,
  lastDayBefore,
  untilText,
} from './accessEnds'
import { endSummary } from './sharing'

export interface AccessEndFieldProps {
  target: string
  endsAt: string | null | undefined
  disabled?: boolean
  disabledReason?: string
  problem?: string
  latest?: string
  latestReason?: string
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onChange: (endsAt: string | null) => void
}

export function AccessEndNote({ endsAt }: { endsAt: string | null | undefined }) {
  if (!endsAt) return null
  return <span className="tw:text-xs tw:text-muted-foreground">{endSummary(endsAt)}</span>
}

export function AccessEndField({
  target,
  endsAt,
  disabled,
  disabledReason,
  problem,
  latest,
  latestReason,
  open: openProp,
  onOpenChange,
  onChange,
}: AccessEndFieldProps) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const furthest = new Date(today)
  furthest.setFullYear(furthest.getFullYear() + 10)
  const limit = latest ? lastDayBefore(latest) : null
  const last = limit && limit < furthest ? limit : furthest
  const closed = last < today
  const clearBlocked = Boolean(latest)
  const [ownOpen, setOwnOpen] = useState(false)
  const controlled = openProp !== undefined
  const open = controlled ? openProp : ownOpen
  const setOpen = (next: boolean) => (controlled ? onOpenChange?.(next) : setOwnOpen(next))
  const [seenOpen, setSeenOpen] = useState(open)
  const [before, setBefore] = useState<string | null>(endsAt ?? null)
  const [givingAgain, setGivingAgain] = useState(false)
  if (open !== seenOpen) {
    setSeenOpen(open)
    if (open && !givingAgain) setBefore(endsAt ?? null)
    if (givingAgain) setGivingAgain(false)
  }
  const cancel = () => {
    if ((endsAt ?? null) !== before) onChange(before)
    setOpen(false)
  }
  if (!open && !problem && endsAt && hasEnded(endsAt))
    return (
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:text-xs tw:text-muted-foreground" title={endedText(endsAt)}>
          {accessEndedText(endsAt)}
        </span>
        <Button
          variant="secondary"
          size="small"
          disabled={disabled || clearBlocked}
          disabledReason={disabled ? disabledReason : clearBlocked ? latestReason : undefined}
          aria-label={`Give access again to ${target}`}
          onClick={() => {
            setBefore(endsAt ?? null)
            setGivingAgain(true)
            onChange(null)
            setOpen(true)
          }}
        >
          Give access again
        </Button>
      </div>
    )
  if (!open && !problem && endsAt)
    return (
      <div>
        <Badge.Root
          variant="pill"
          color={endsSoon(endsAt) ? 'warning-subtle' : 'neutral-subtle'}
          title={endSummary(endsAt)}
        >
          {disabled ? (
            <Badge.Label>{untilText(endsAt)}</Badge.Label>
          ) : (
            <Badge.Label asChild>
              <Badge.Button
                aria-label={`Change the access end date for ${target}. ${endSummary(endsAt)}`}
                onClick={() => setOpen(true)}
              >
                <Calendar aria-hidden size={12} />
                {untilText(endsAt)}
              </Badge.Button>
            </Badge.Label>
          )}
        </Badge.Root>
      </div>
    )
  if (!endsAt && !open && !problem)
    return controlled ? null : (
      <div>
        <Button
          variant="invisible"
          size="small"
          disabled={disabled}
          disabledReason={disabled ? disabledReason : undefined}
          aria-label={`Add an access end date for ${target}`}
          onClick={() => setOpen(true)}
        >
          Add end date
        </Button>
      </div>
    )
  return (
    <FormGroup>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Label>Access ends</Label>
        <DateInput
          autoFocus={open && !endsAt}
          aria-label={`Access ends for ${target}`}
          placeholder="No end date"
          value={dayOfEnd(endsAt)}
          disabled={disabled || closed}
          onValueChange={(day) => {
            onChange(day ? endFromDay(day) : null)
            if (controlled && day) setOpen(false)
          }}
          startMonth={today}
          endMonth={closed ? today : last}
          disabledDays={[{ before: today }, { after: last }]}
        />
        {controlled && (
          <Button variant="invisible" size="small" onClick={cancel}>
            Cancel
          </Button>
        )}
        {endsAt && (
          <Button
            variant="invisible"
            size="small"
            disabled={disabled || clearBlocked}
            disabledReason={disabled ? disabledReason : clearBlocked ? latestReason : undefined}
            aria-label={`Clear the access end date for ${target}`}
            onClick={() => {
              onChange(null)
              setOpen(false)
            }}
          >
            Clear
          </Button>
        )}
      </div>
      {endsAt && <FormGroup.Help>{endSummary(endsAt)}</FormGroup.Help>}
      {closed && !disabled && latestReason && <FormGroup.Help>{latestReason}</FormGroup.Help>}
      {problem && <FormGroup.Error role="alert">{problem}</FormGroup.Error>}
    </FormGroup>
  )
}

export const endedAccess = (endsAt: string | null | undefined): boolean => hasEnded(endsAt)
