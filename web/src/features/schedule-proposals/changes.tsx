import { ButtonInline } from '@keboola/design'
import { useState } from 'react'
import { dateTime, Note } from '../../patterns'
import { actionOf, type ScheduleProposal } from './api'

const PROMPT_PREVIEW_CHARS = 280

type Terms = NonNullable<ScheduleProposal['after']>

const FIELD_LABEL: Record<string, string> = {
  name: 'Name',
  schedule: 'Cadence',
  timezone: 'Time zone',
  prompt: 'Prompt',
}

export function PromptText({ prompt }: { prompt: string }) {
  const [open, setOpen] = useState(false)
  const long = prompt.length > PROMPT_PREVIEW_CHARS
  const shown = long && !open ? `${prompt.slice(0, PROMPT_PREVIEW_CHARS).trimEnd()}…` : prompt
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <p className="tw:m-0 tw:whitespace-pre-wrap tw:text-sm">{shown}</p>
      {long && (
        <ButtonInline onClick={() => setOpen((value) => !value)} aria-expanded={open}>
          {open ? 'Show less' : 'Show the full prompt'}
        </ButtonInline>
      )}
    </div>
  )
}

function fieldText(terms: Terms, field: string): string {
  if (field === 'schedule') return terms.schedule_label ?? terms.schedule
  return String(terms[field as keyof Terms] ?? '')
}

function FieldChange({ field, before, after }: { field: string; before: Terms; after: Terms }) {
  if (field === 'prompt') {
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <span className="tw:text-sm tw:font-semibold">{FIELD_LABEL[field]}</span>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:text-muted-foreground">
          <span className="tw:text-xs">Before</span>
          <PromptText prompt={before.prompt} />
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5">
          <span className="tw:text-xs tw:text-muted-foreground">After</span>
          <PromptText prompt={after.prompt} />
        </div>
      </div>
    )
  }
  return (
    <p className="tw:m-0 tw:text-sm">
      <span className="tw:font-semibold">{FIELD_LABEL[field] ?? field}: </span>
      <span className="tw:text-muted-foreground">{fieldText(before, field)}</span>
      <span aria-hidden> → </span>
      <span className="tw:sr-only"> becomes </span>
      <span>{fieldText(after, field)}</span>
    </p>
  )
}

type ScheduleTool = ScheduleProposal['tools'][number]

function bySource(tools: ScheduleTool[]): string {
  const groups = new Map<string, ScheduleTool[]>()
  for (const tool of tools) groups.set(tool.source, [...(groups.get(tool.source) ?? []), tool])
  return [...groups]
    .map(([source, group]) =>
      group.some((tool) => tool.implied)
        ? `${source} (everything it can read)`
        : `${source}: ${group.map((tool) => tool.name).join(', ')}`,
    )
    .join(' · ')
}

function toolsHeading(row: ScheduleProposal): string | null {
  if (row.status === 'applied') return 'Runs without asking you'
  if (row.status === 'pending' && !row.stale) return 'Will run without asking you'
  return null
}

function ScheduleTools({ row }: { row: ScheduleProposal }) {
  const heading = toolsHeading(row)
  if (row.tools.length === 0 || heading === null) return null
  const reads = row.tools.filter((tool) => !tool.mutating)
  const apps = row.tools.filter((tool) => tool.key.startsWith('app_append:'))
  const writes = row.tools.filter((tool) => tool.mutating && !apps.includes(tool))
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
      <span className="tw:font-semibold">{heading}</span>
      {reads.length > 0 && <p className="tw:m-0">Reads with {bySource(reads)}</p>}
      {writes.length > 0 && <p className="tw:m-0">Can change data with {bySource(writes)}</p>}
      {apps.length > 0 && (
        <p className="tw:m-0">
          Can add rows to the tables of {apps.map((tool) => tool.name).join(', ')}
        </p>
      )}
    </div>
  )
}

function NextRuns({ row }: { row: ScheduleProposal }) {
  if (row.next_runs.length === 0) return null
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      Next runs after the change (your time): {row.next_runs.map((at) => dateTime(at)).join(' · ')}
    </p>
  )
}

export function ProposalChanges({
  row,
  drawn = false,
}: {
  row: ScheduleProposal
  drawn?: boolean
}) {
  const action = actionOf(row)
  const target = row.before ?? row.after
  if (action === 'create' || !target) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        {!drawn && (
          <p className="tw:m-0 tw:text-sm">
            <span className="tw:font-semibold">{row.schedule_label ?? row.schedule}</span>
            <span className="tw:text-muted-foreground"> · {row.timezone}</span>
          </p>
        )}
        <PromptText prompt={row.prompt} />
        <ScheduleTools row={row} />
        {!drawn && <NextRuns row={row} />}
      </div>
    )
  }
  if (action === 'update' && row.before && row.after) {
    const before = row.before
    const after = row.after
    const fields = row.changed_fields.filter((field) => !drawn || field !== 'schedule')
    if (drawn && fields.length === 0 && row.tools.length === 0) return null
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        {fields.map((field) => (
          <FieldChange key={field} field={field} before={before} after={after} />
        ))}
        <ScheduleTools row={row} />
        {!drawn && <NextRuns row={row} />}
      </div>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm">
        <span className="tw:font-semibold">{target.name}</span>
        <span className="tw:text-muted-foreground">
          {' '}
          · {target.schedule_label ?? target.schedule} · {target.timezone}
        </span>
      </p>
      {action === 'pause' && (
        <p className="tw:m-0 tw:text-sm">It stops running until you resume it.</p>
      )}
      {action === 'resume' && (
        <p className="tw:m-0 tw:text-sm">
          It runs again from the next slot after you press Resume; missed runs are not made up.
        </p>
      )}
      {action === 'delete' && (
        <p className="tw:m-0 tw:text-sm">
          Future runs stop. A run already queued or running finishes, and the run history stays.
        </p>
      )}
      <NextRuns row={row} />
    </div>
  )
}

export function ProposalStateNote({ row }: { row: ScheduleProposal }) {
  if (row.status === 'superseded') {
    return (
      <Note tone="neutral">
        Superseded by a newer proposal for this schedule. Use the newer card, or ask your agent
        again.
      </Note>
    )
  }
  if (row.status === 'pending' && row.stale) {
    return (
      <Note tone="neutral">
        This schedule changed after the agent proposed this, so nothing can be applied from here.
        Ask your agent again and it will propose the change on the current version.
      </Note>
    )
  }
  if (row.status === 'expired') {
    return (
      <Note tone="neutral">
        This proposal expired before anyone applied it. Ask your agent to propose it again.
      </Note>
    )
  }
  return null
}
