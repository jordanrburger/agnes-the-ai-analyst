import { Badge, Button, DatePicker, FormGroup } from '@keboola/design'
import { Calendar, XIcon } from '@keboola/design/icons'
import { useState } from 'react'
import { IconButton } from '../../patterns'
import {
  accessEndedText,
  dayOfEnd,
  endFromDay,
  endOfDayText,
  endPresets,
  endedText,
  endsSoon,
  hasEnded,
  lastDayBefore,
  lastDayText,
  untilText,
  weekStartFor,
} from './accessEnds'
import { endSummary } from './sharing'

export interface AccessEndFieldProps {
  target: string
  label?: string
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
  label = 'Access ends',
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
  const [picking, setPicking] = useState(false)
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
          <Calendar aria-hidden size={14} />
          Add end date
        </Button>
      </div>
    )
  const chosen = dayOfEnd(endsAt)
  const presets = closed ? [] : endPresets(today, last)
  const sameDay = (a: Date | null, b: Date) => !!a && a.getTime() === b.getTime()
  const fromPreset = presets.some((preset) => sameDay(chosen, preset.day))
  const pick = (day: Date) => {
    onChange(endFromDay(day))
    setPicking(false)
    if (controlled) setOpen(false)
  }
  const off = disabled || closed
  return (
    <FormGroup>
      <div
        role="group"
        aria-label={`${label} for ${target}`}
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-1.5"
      >
        <span className="tw:mr-1 tw:text-xs tw:font-semibold tw:text-muted-foreground">
          {label}
        </span>
        {presets.map((preset, index) => (
          <Button
            key={preset.label}
            variant={sameDay(chosen, preset.day) ? 'primary' : 'secondary'}
            size="small"
            autoFocus={open && !endsAt && index === 0}
            disabled={off}
            disabledReason={disabled ? disabledReason : closed ? latestReason : undefined}
            aria-pressed={sameDay(chosen, preset.day)}
            title={endOfDayText(endFromDay(preset.day)) ?? undefined}
            onClick={() => pick(preset.day)}
          >
            {preset.label}
          </Button>
        ))}
        <DatePicker
          mode="single"
          open={picking}
          onOpenChange={(next) => setPicking(off ? false : next)}
          selected={chosen ?? undefined}
          defaultMonth={chosen ?? today}
          onSelect={(day: Date | undefined) => day && pick(day)}
          weekStartsOn={weekStartFor(
            typeof navigator === 'undefined' ? undefined : navigator.language,
          )}
          startMonth={today}
          endMonth={closed ? today : last}
          disabled={[{ before: today }, { after: last }]}
          align="start"
          alignOffset={0}
          sideOffset={6}
        >
          <Button
            variant={chosen && !fromPreset ? 'primary' : 'secondary'}
            size="small"
            disabled={off}
            disabledReason={disabled ? disabledReason : closed ? latestReason : undefined}
            aria-label={`Pick the last day of access for ${target}`}
          >
            <Calendar aria-hidden size={14} />
            {endsAt && chosen && !fromPreset ? lastDayText(endsAt) : 'Pick a date…'}
          </Button>
        </DatePicker>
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
        {controlled && (
          <IconButton label="Cancel" variant="invisible" size="icon-sm" onClick={cancel}>
            <XIcon aria-hidden size={16} />
          </IconButton>
        )}
      </div>
      {endsAt && <FormGroup.Help>{endOfDayText(endsAt) ?? endSummary(endsAt)}</FormGroup.Help>}
      {closed && !disabled && latestReason && <FormGroup.Help>{latestReason}</FormGroup.Help>}
      {problem && <FormGroup.Error role="alert">{problem}</FormGroup.Error>}
    </FormGroup>
  )
}

export const endedAccess = (endsAt: string | null | undefined): boolean => hasEnded(endsAt)
