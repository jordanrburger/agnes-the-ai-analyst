import { Button, DateInput, FormGroup, Label } from '@keboola/design'
import { useState } from 'react'
import { dayOfEnd, endFromDay, lastDayBefore } from './accessEnds'
import { endSummary } from './sharing'

export interface AccessEndFieldProps {
  target: string
  endsAt: string | null | undefined
  disabled?: boolean
  disabledReason?: string
  problem?: string
  latest?: string
  latestReason?: string
  onChange: (endsAt: string | null) => void
}

const isEnded = (endsAt: string) => Date.parse(endsAt) <= Date.now()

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
  const [open, setOpen] = useState(false)
  if (!endsAt && !open && !problem)
    return (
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
          onValueChange={(day) => onChange(day ? endFromDay(day) : null)}
          startMonth={today}
          endMonth={closed ? today : last}
          disabledDays={[{ before: today }, { after: last }]}
        />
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

export const endedAccess = (endsAt: string | null | undefined): boolean =>
  Boolean(endsAt) && isEnded(endsAt as string)
