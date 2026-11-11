import { Button, DateInput, FormGroup } from '@keboola/design'
import { dayOfEnd, endFromDay } from './accessEnds'
import { endSummary } from './sharing'

export interface AccessEndFieldProps {
  target: string
  endsAt: string | null | undefined
  disabled?: boolean
  disabledReason?: string
  problem?: string
  onChange: (endsAt: string | null) => void
}

const isEnded = (endsAt: string) => Date.parse(endsAt) <= Date.now()

export function AccessEndNote({ endsAt }: { endsAt: string | null | undefined }) {
  if (!endsAt) return null
  return (
    <span className="tw:text-xs tw:text-muted-foreground">
      {endSummary(endsAt)}
    </span>
  )
}

export function AccessEndField({
  target,
  endsAt,
  disabled,
  disabledReason,
  problem,
  onChange,
}: AccessEndFieldProps) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const last = new Date(today)
  last.setFullYear(last.getFullYear() + 10)
  return (
    <FormGroup>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:text-xs tw:text-muted-foreground">Access ends</span>
        <DateInput
          aria-label={`Access ends for ${target}`}
          placeholder="No end date"
          value={dayOfEnd(endsAt)}
          disabled={disabled}
          onValueChange={(day) => onChange(day ? endFromDay(day) : null)}
          startMonth={today}
          endMonth={last}
          disabledDays={[{ before: today }, { after: last }]}
        />
        {endsAt && (
          <Button
            variant="invisible"
            size="small"
            disabled={disabled}
            disabledReason={disabled ? disabledReason : undefined}
            aria-label={`Clear the access end date for ${target}`}
            onClick={() => onChange(null)}
          >
            Clear
          </Button>
        )}
      </div>
      <AccessEndNote endsAt={endsAt} />
      {problem && <FormGroup.Error role="alert">{problem}</FormGroup.Error>}
    </FormGroup>
  )
}

export const endedAccess = (endsAt: string | null | undefined): boolean =>
  Boolean(endsAt) && isEnded(endsAt as string)
