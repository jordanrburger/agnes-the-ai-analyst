import { DateRangePicker, type DateRange } from '@keboola/design'

export interface DateRangeValue {
  since: string
  until: string
}

export interface DateRangeFilterProps {
  value: DateRangeValue
  onChange: (value: DateRangeValue) => void
  placeholder?: string
  disabled?: boolean
  presets?: DatePreset[]
}

export interface DatePreset {
  label: string
  days?: number
}

const DEFAULT_DATE_PRESETS: DatePreset[] = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: 30 },
  { label: 'Last 90 days', days: 90 },
  { label: 'All time' },
]

export function parseDay(day: string): Date | undefined {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day)
  if (!match) return undefined
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
}

function formatDay(date: Date | undefined): string {
  if (!date) return ''
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

export function dayAfter(day: string): string {
  const date = parseDay(day)
  if (!date) return day
  return formatDay(new Date(date.getFullYear(), date.getMonth(), date.getDate() + 1))
}

export function lastDays(days: number): DateRangeValue {
  const range = daysAgo(days)
  return { since: formatDay(range.from), until: formatDay(range.to) }
}

function daysAgo(days: number): DateRange {
  const to = new Date()
  const from = new Date(to.getFullYear(), to.getMonth(), to.getDate() - days)
  return { from, to }
}

function shortDay(date: Date): string {
  const sameYear = date.getFullYear() === new Date().getFullYear()
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: sameYear ? undefined : 'numeric',
  })
}

function resolvePresets(presets: DatePreset[]) {
  return presets.map((preset) =>
    preset.days === undefined
      ? { label: preset.label }
      : { label: preset.label, range: daysAgo(preset.days) },
  )
}

export function DateRangeFilter({
  value,
  onChange,
  placeholder = 'All time',
  disabled,
  presets = DEFAULT_DATE_PRESETS,
}: DateRangeFilterProps) {
  const from = parseDay(value.since)
  const to = parseDay(value.until)
  const range: DateRange | undefined = from ? { from, to } : undefined
  const options = resolvePresets(presets)
  const preset = options.find(
    (candidate) =>
      candidate.range &&
      formatDay(candidate.range.from) === value.since &&
      formatDay(candidate.range.to) === value.until,
  )
  return (
    <DateRangePicker
      value={range}
      onChange={(next) => onChange({ since: formatDay(next?.from), until: formatDay(next?.to) })}
      presets={options}
      label={preset?.label}
      formatDate={shortDay}
      placeholder={placeholder}
      disabled={disabled}
      disabledDays={{ after: new Date() }}
      align="end"
    />
  )
}
