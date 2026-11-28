import {
  Combobox,
  FormGroup,
  Label,
  NumberInput,
  Select,
  TextInput,
  TimeInput,
  ToggleGroup,
} from '@keboola/design'
import { Fragment, useId, useMemo, type ReactNode } from 'react'
import {
  CADENCE_KINDS,
  DAY_NAMES,
  DEFAULT_KINDS,
  WEEK_ORDER,
  cadenceDays,
  isCadenceKind,
  isClockKind,
  runWhen,
  timeZoneOptions,
  zoneName,
  zoneWords,
  type Cadence,
  type CadenceKind,
} from './cadence'
import { localTimeZone } from './moment'
import { pluralWord } from './pluralize'
import { matchesAllTerms } from './quickFilter'
import { Timestamp } from './Timestamp'

export interface CadenceZonePicker {
  value: string
  onChange: (zone: string) => void
}

export interface CadenceEditorProps {
  cadence: Cadence
  custom: string
  zone: string
  disabled: boolean
  preview: ReactNode
  customHelp: ReactNode
  customPlaceholder?: string
  kinds?: readonly CadenceKind[]
  afterMin?: number
  zonePicker?: CadenceZonePicker
  nextRuns?: readonly Date[]
  now?: Date
  onCadence: (cadence: Cadence) => void
  onCustom: (text: string) => void
}

const AFTER_MAX = 366 * 24 * 60

const clampTo = (value: number | null, min: number, max: number, fallback: number): number =>
  value === null || Number.isNaN(value) ? fallback : Math.max(min, Math.min(max, Math.round(value)))

function ZoneField({ picker, disabled }: { picker: CadenceZonePicker; disabled: boolean }) {
  const id = useId()
  const options = useMemo(() => timeZoneOptions(picker.value), [picker.value])
  return (
    <FormGroup>
      <Label htmlFor={id}>Time zone</Label>
      <Combobox<{ value: string; label: string }>
        id={id}
        items={options}
        value={options.find((option) => option.value === picker.value) ?? null}
        disabled={disabled}
        allowClear={false}
        virtualized
        filter={(option, query) => matchesAllTerms(option.label, query)}
        itemToStringLabel={(option) => option.label}
        isItemEqualToValue={(a, b) => a.value === b.value}
        onValueChange={(next) => {
          if (next) picker.onChange(next.value)
        }}
      />
    </FormGroup>
  )
}

function NextRuns({ runs, now }: { runs: readonly Date[]; now: Date }) {
  const mine = localTimeZone()
  return (
    <FormGroup.Help aria-live="polite">
      {`Next ${pluralWord(runs.length, 'run')}, in your time${mine ? ` (${zoneName(mine)})` : ''}: `}
      {runs.map((run, index) => (
        <Fragment key={run.toISOString()}>
          {index > 0 ? ' · ' : ''}
          <Timestamp value={run} label={runWhen(run, now)} focusable={false} />
        </Fragment>
      ))}
    </FormGroup.Help>
  )
}

export function CadenceEditor({
  cadence,
  custom,
  zone,
  disabled,
  preview,
  customHelp,
  customPlaceholder = 'e.g. cron 0 7 1 * *',
  kinds = DEFAULT_KINDS,
  afterMin = 1,
  zonePicker,
  nextRuns,
  now = new Date(),
  onCadence,
  onCustom,
}: CadenceEditorProps) {
  const set = (fields: Partial<Cadence>) => onCadence({ ...cadence, ...fields })
  const timed = isClockKind(cadence.kind)
  const items = CADENCE_KINDS.filter((kind) => kinds.includes(kind.value))
  const zoned = zonePicker && (timed || cadence.kind === 'custom')
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Select
          aria-label="How often"
          value={cadence.kind}
          disabled={disabled}
          items={items}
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
        {cadence.kind === 'after' && (
          <>
            <NumberInput
              aria-label="Minutes after the previous run"
              min={afterMin}
              max={AFTER_MAX}
              step={1}
              value={cadence.n}
              disabled={disabled}
              onValueChange={(n) => set({ n: clampTo(n, afterMin, AFTER_MAX, afterMin) })}
            />
            <span className="tw:text-sm">
              {pluralWord(cadence.n, 'minute')} after the previous run finishes
            </span>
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
              aria-label={zonePicker ? 'Time of day' : 'Time of day, your time'}
              value={cadence.time}
              disabled={disabled}
              onValueChange={(time) => time && set({ time })}
            />
            {!zonePicker && (
              <span className="tw:text-sm tw:text-muted-foreground">{zoneWords(zone)}</span>
            )}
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
            value={custom}
            disabled={disabled}
            autoComplete="off"
            placeholder={customPlaceholder}
            onValueChange={onCustom}
          />
          <FormGroup.Help>{customHelp}</FormGroup.Help>
        </>
      ) : (
        <FormGroup.Help aria-live="polite">{preview}</FormGroup.Help>
      )}
      {zoned && <ZoneField picker={zonePicker} disabled={disabled} />}
      {nextRuns && nextRuns.length > 0 && <NextRuns runs={nextRuns} now={now} />}
    </div>
  )
}
