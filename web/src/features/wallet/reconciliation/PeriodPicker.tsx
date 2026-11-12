import { Button, FormGroup, Label, Select, type SelectItem } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { PeriodBounds } from '../api/reconciliation'
import { CUSTOM, dayAfter, dayBefore, monthPresets, presetFor } from './period'

export interface PeriodPickerProps {
  period: PeriodBounds
  onChange: (period: PeriodBounds) => void
}

export function PeriodPicker({ period, onChange }: PeriodPickerProps) {
  const presets = useMemo(() => monthPresets(), [])
  const items: SelectItem[] = useMemo(
    () => [
      ...presets.map((p) => ({ value: p.value, label: p.label })),
      { value: CUSTOM, label: 'Custom range', disabled: true },
    ],
    [presets],
  )
  const [from, setFrom] = useState(period.since)
  const [to, setTo] = useState(dayBefore(period.until))
  const rangeValid = from !== '' && to !== '' && from <= to

  return (
    <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-4">
      <FormGroup>
        <Label htmlFor="wallet-recon-period">Period</Label>
        <Select
          id="wallet-recon-period"
          aria-label="Period"
          items={items}
          value={presetFor(period, presets)}
          onValueChange={(value) => {
            const preset = presets.find((p) => p.value === value)
            if (preset) onChange(preset.bounds)
          }}
        />
      </FormGroup>
      <form
        aria-label="Custom range"
        className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (rangeValid) onChange({ since: from, until: dayAfter(to) })
        }}
      >
        <FormGroup>
          <Label htmlFor="wallet-recon-from">From</Label>
          <FormGroup.TextInput
            id="wallet-recon-from"
            type="date"
            value={from}
            onValueChange={setFrom}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="wallet-recon-to">To (inclusive)</Label>
          <FormGroup.TextInput id="wallet-recon-to" type="date" value={to} onValueChange={setTo} />
        </FormGroup>
        <Button
          type="submit"
          variant="secondary"
          disabledReason={rangeValid ? undefined : 'Pick a start date on or before the end date.'}
        >
          Apply range
        </Button>
      </form>
    </div>
  )
}
