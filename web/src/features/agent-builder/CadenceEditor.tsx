import { FormGroup, NumberInput, Select, TextInput, TimeInput, ToggleGroup } from '@keboola/design'
import {
  CADENCE_KINDS,
  DAY_NAMES,
  WEEK_ORDER,
  cadenceDays,
  cadencePreview,
  isCadenceKind,
  zoneWords,
  type Cadence,
} from './cadence'
import { pluralWord } from '../../patterns/pluralize'

export interface CadenceEditorProps {
  cadence: Cadence
  schedule: string
  timezone: string
  zone: string
  now: Date
  disabled: boolean
  onCadence: (cadence: Cadence) => void
  onSchedule: (schedule: string) => void
}

const clampTo = (value: number | null, min: number, max: number, fallback: number): number =>
  value === null || Number.isNaN(value) ? fallback : Math.max(min, Math.min(max, Math.round(value)))

export function CadenceEditor({
  cadence,
  schedule,
  timezone,
  zone,
  now,
  disabled,
  onCadence,
  onSchedule,
}: CadenceEditorProps) {
  const set = (fields: Partial<Cadence>) => onCadence({ ...cadence, ...fields })
  const timed = cadence.kind !== 'hourly' && cadence.kind !== 'custom'
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Select
          aria-label="How often"
          value={cadence.kind}
          disabled={disabled}
          items={CADENCE_KINDS}
          onValueChange={(kind) => isCadenceKind(kind) && set({ kind })}
        />
        {cadence.kind === 'hourly' && (
          <>
            <span className="tw:text-sm">every</span>
            <NumberInput
              aria-label="Hours between runs"
              min={1}
              max={23}
              step={1}
              value={cadence.n}
              disabled={disabled}
              onValueChange={(n) => set({ n: clampTo(n, 1, 23, 1) })}
            />
            <span className="tw:text-sm">{pluralWord(cadence.n, 'hour')}</span>
          </>
        )}
        {cadence.kind === 'monthly' && (
          <>
            <span className="tw:text-sm">on day</span>
            <NumberInput
              aria-label="Day of the month"
              min={1}
              max={28}
              step={1}
              value={cadence.dom}
              disabled={disabled}
              onValueChange={(dom) => set({ dom: dom === null ? 0 : Math.round(dom) })}
            />
          </>
        )}
        {timed && (
          <>
            <span className="tw:text-sm">at</span>
            <TimeInput
              aria-label="Time of day, your time"
              value={cadence.time}
              disabled={disabled}
              onValueChange={(time) => time && set({ time })}
            />
            <span className="tw:text-sm tw:text-muted-foreground">{zoneWords(zone)}</span>
          </>
        )}
      </div>
      {cadence.kind === 'days' && (
        <ToggleGroup
          type="multiple"
          aria-label="Days of the week"
          value={cadenceDays(cadence.days).map(String)}
          disabled={disabled}
          onValueChange={(days: string[]) => set({ days: cadenceDays(days.map(Number)) })}
        >
          {WEEK_ORDER.map((day) => (
            <ToggleGroup.Item key={day} value={String(day)} aria-label={DAY_NAMES[day]}>
              {DAY_NAMES[day].slice(0, 3)}
            </ToggleGroup.Item>
          ))}
        </ToggleGroup>
      )}
      {cadence.kind === 'custom' ? (
        <>
          <TextInput
            aria-label="Cadence"
            value={schedule}
            disabled={disabled}
            autoComplete="off"
            placeholder="e.g. cron 0 7 1 * *"
            onValueChange={onSchedule}
          />
          <FormGroup.Help>
            Formats: <code>every 30m</code> / <code>every 2h</code> · <code>daily 07:00</code>{' '}
            (comma-separate several times) · <code>cron 0 7 * * 1-5</code>, with the word{' '}
            <code>cron</code> first. Custom times are {timezone ? `in ${timezone}` : 'UTC'}.
          </FormGroup.Help>
        </>
      ) : (
        <FormGroup.Help aria-live="polite">
          {cadencePreview(cadence, timezone, zone, now)}
        </FormGroup.Help>
      )}
    </div>
  )
}
