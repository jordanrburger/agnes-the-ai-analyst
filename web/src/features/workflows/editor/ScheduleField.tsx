import { FieldItem } from '@keboola/design'
import { useMemo, useState } from 'react'
import { CadenceEditor } from '../../../patterns/CadenceEditor'
import type { Cadence } from '../../../patterns/cadence'
import type { CustomFieldProps, FormField, FormValues } from '../../../patterns/FormPage'
import {
  WORKFLOW_KINDS,
  composeWorkflowSchedule,
  defaultSchedule,
  isCron,
  parseWorkflowSchedule,
  readScheduleValue,
  schedulePreview,
  scheduleValue,
  zoneLabel,
} from '../schedule'

export interface ScheduleFieldSpec {
  name: string
  label: string
  problems: readonly string[]
  visibleWhen: (values: FormValues) => boolean
  nextRuns?: readonly string[]
  hasTimeLimit: boolean
  afterMin: number
}

const CUSTOM_HELP = (
  <>
    <code>every 30m</code>, <code>every 3h</code>, <code>after 30m</code>, or{' '}
    <code>cron 0 8 * * 1-5</code> with the word <code>cron</code> first. A cron schedule runs in the
    time zone below; <code>every</code> and <code>after</code> count from when the workflow is
    turned on or the previous run finished.
  </>
)

const AFTER_DEFAULT = 30

function steady(previous: Cadence, next: Cadence, afterMin: number): Cadence {
  if (next.kind !== previous.kind && next.kind === 'after')
    return { ...next, n: Math.max(afterMin, AFTER_DEFAULT) }
  if (next.kind !== previous.kind && next.kind === 'hourly') return { ...next, n: 1 }
  if (next.kind === 'days' && next.days.length === 0) return { ...next, days: previous.days }
  if (next.kind === 'monthly') {
    const dom = Math.round(next.dom) || 0
    if (dom < 1) return { ...next, dom: previous.dom }
    if (dom > 28) return { ...next, dom: 28 }
  }
  return next
}

interface Shown {
  source: string
  cadence: Cadence
  custom: string
  zone: string
}

function shownFrom(value: string): Shown {
  const read = readScheduleValue(value) ?? defaultSchedule()
  return {
    source: value,
    cadence: parseWorkflowSchedule(read.schedule),
    custom: read.schedule,
    zone: read.timezone,
  }
}

function ScheduleEditor({
  label,
  help,
  value,
  onChange,
  nextRuns,
  hasTimeLimit,
  afterMin,
}: CustomFieldProps & Omit<ScheduleFieldSpec, 'name' | 'label' | 'problems' | 'visibleWhen'>) {
  const [shown, setShown] = useState(() => shownFrom(value))
  if (value !== shown.source) setShown(shownFrom(value))
  const runs = useMemo(() => (nextRuns ?? []).map((at) => new Date(at)), [nextRuns])
  const { cadence, custom, zone } = shown
  const emit = (next: Omit<Shown, 'source'>) => {
    const written =
      next.cadence.kind === 'custom' ? next.custom : composeWorkflowSchedule(next.cadence)
    const schedule = (written ?? '').trim()
    const sent = scheduleValue({ schedule, timezone: isCron(schedule) ? next.zone : '' })
    setShown({ ...next, source: sent })
    onChange(sent)
  }
  return (
    <FieldItem label={label} help={help} labelling="aria-labelledby">
      {() => (
        <CadenceEditor
          cadence={cadence}
          custom={custom}
          zone={zoneLabel(zone)}
          disabled={false}
          kinds={WORKFLOW_KINDS}
          afterMin={afterMin}
          zonePicker={{
            value: zone || 'UTC',
            onChange: (picked) => emit({ cadence, custom, zone: picked === 'UTC' ? '' : picked }),
          }}
          nextRuns={runs}
          preview={schedulePreview(cadence, zone, hasTimeLimit)}
          customHelp={CUSTOM_HELP}
          onCadence={(picked) => {
            const next = steady(cadence, picked, afterMin)
            const text = next.kind === 'custom' ? custom : (composeWorkflowSchedule(next) ?? custom)
            emit({ cadence: next, custom: text, zone })
          }}
          onCustom={(text) => emit({ cadence, custom: text, zone })}
        />
      )}
    </FieldItem>
  )
}

export function scheduleField(spec: ScheduleFieldSpec): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    problems: spec.problems,
    visibleWhen: spec.visibleWhen,
    render: (field) => (
      <ScheduleEditor
        {...field}
        nextRuns={spec.nextRuns}
        hasTimeLimit={spec.hasTimeLimit}
        afterMin={spec.afterMin}
      />
    ),
  }
}
