import { Button, Checkbox, FormGroup, Label } from '@keboola/design'
import { useState } from 'react'
import type { Allowance } from '../api/allowances'
import type { PersonRef } from '../api/people'
import { MUTED } from '../shell/StatusBadge'
import { PersonName, personLabel, utcText } from '../ui'
import { PersonPicker } from './PersonPicker'

export const FROZEN_LABEL = 'Frozen — stop this person’s agents from spending'

export interface AllowanceDraft {
  user: PersonRef
  daily_usd: string
  monthly_usd: string
  frozen: boolean
}

export interface AllowanceFormProps {
  allowance: Allowance | null
  busy: boolean
  error: string | null
  search: (q: string) => Promise<PersonRef[]>
  onSubmit: (draft: AllowanceDraft) => void
}

function FrozenNow({ allowance }: { allowance: Allowance }) {
  const by = allowance.frozen_by ? personLabel(allowance.frozen_by) : 'an unknown person'
  const at = allowance.frozen_at ? utcText(allowance.frozen_at) : 'an unrecorded time'
  return (
    <p className={`${MUTED} tw:text-sm tw:whitespace-pre-wrap tw:m-0`}>
      {`Frozen by ${by} at ${at}. Reason: ${allowance.frozen_reason || 'none recorded'}. Untick and save to let this person’s agents spend again.`}
    </p>
  )
}

export function AllowanceForm({ allowance, busy, error, search, onSubmit }: AllowanceFormProps) {
  const [person, setPerson] = useState<PersonRef | null>(allowance?.user ?? null)
  const [daily, setDaily] = useState(allowance?.daily_usd ?? '')
  const [monthly, setMonthly] = useState(allowance?.monthly_usd ?? '')
  const [frozen, setFrozen] = useState(allowance?.frozen ?? false)
  const ready = person !== null && daily.trim() !== '' && monthly.trim() !== ''

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {allowance ? (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <span>Person</span>
          <PersonName person={allowance.user} />
        </div>
      ) : (
        <PersonPicker value={person} onChange={setPerson} search={search} />
      )}
      <FormGroup>
        <Label htmlFor="wallet-allowance-daily">
          Daily limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-allowance-daily"
          inputMode="decimal"
          autoComplete="off"
          value={daily}
          onValueChange={setDaily}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="wallet-allowance-monthly">
          Monthly limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-allowance-monthly"
          inputMode="decimal"
          autoComplete="off"
          value={monthly}
          onValueChange={setMonthly}
        />
      </FormGroup>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:items-center tw:gap-2">
          <Checkbox
            id="wallet-allowance-frozen"
            checked={frozen}
            onCheckedChange={(checked) => setFrozen(checked === true)}
          />
          <label htmlFor="wallet-allowance-frozen">{FROZEN_LABEL}</label>
        </div>
        {allowance?.frozen && <FrozenNow allowance={allowance} />}
        {frozen && !allowance?.frozen && (
          <p className={`${MUTED} tw:text-sm tw:m-0`}>
            You will be asked for a reason before the freeze is saved.
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="tw:text-destructive">
          {error}
        </p>
      )}
      <Button
        type="button"
        variant="primary"
        disabled={busy}
        disabledReason={ready ? undefined : 'Pick a person and enter the daily and monthly limits.'}
        onClick={() =>
          person &&
          onSubmit({
            user: person,
            daily_usd: daily.trim(),
            monthly_usd: monthly.trim(),
            frozen,
          })
        }
      >
        Save allowance
      </Button>
    </div>
  )
}
