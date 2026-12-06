import {
  StatusMark,
  STATUS_WORDS,
  TitleCell,
  Timestamp,
  type Column,
  type Facet,
  type IndexOrdering,
  ORDER_LABELS,
} from '../../patterns'
import { whenShort } from '../agents-list/when'
import { workflowPage, workflowRunHref } from './paths'
import { listState, personLabel, workflowState } from './present'
import { rejectedWord, runMark } from './runs'
import { useWaitingRunIds } from './waitingRuns'
import type { Viewer, WorkflowListItem } from './types'

export const UNTITLED = 'Untitled workflow'

export function workflowTitle(row: { title?: string | null }): string {
  return row.title?.trim() || UNTITLED
}

export function ownerOf(row: WorkflowListItem, viewer: Viewer): string {
  if (!row.owner_user_id) return 'Nobody yet'
  return personLabel(row.owner_name, row.owner_email, row.owner_user_id, viewer)
}

export function searchText(row: WorkflowListItem): string[] {
  return [workflowTitle(row), row.owner_name ?? '', row.owner_email ?? '']
}

const MARKED_TONES = new Set(['failed', 'needs-you', 'running'])
const QUIET = 'tw:text-muted-foreground'

function stateRank(row: WorkflowListItem): number {
  if (row.open_live_run) return 0
  return workflowState(row).kind === 'active' ? 1 : 2
}

function activityOf(row: WorkflowListItem): number {
  return Date.parse(row.latest_run_activity_at ?? row.updated_at)
}

function createdOf(row: WorkflowListItem): number {
  return Date.parse(row.created_at ?? row.updated_at)
}

export function byStateThenActivity(a: WorkflowListItem, b: WorkflowListItem): number {
  return (
    stateRank(a) - stateRank(b) ||
    activityOf(b) - activityOf(a) ||
    b.artifact_id.localeCompare(a.artifact_id)
  )
}

export function workflowHref(row: WorkflowListItem): string {
  const page = workflowPage(row.artifact_id, row.instance)
  if (!row.open_live_run) return page
  return workflowRunHref(row.artifact_id, row.open_live_run.id, row.instance)
}

export const ORDERINGS: IndexOrdering<WorkflowListItem>[] = [
  {
    id: 'updated',
    label: 'Running first',
    compare: byStateThenActivity,
  },
  {
    id: 'name',
    label: ORDER_LABELS.name,
    compare: (a, b) => workflowTitle(a).localeCompare(workflowTitle(b)),
  },
  {
    id: 'created',
    label: ORDER_LABELS.created,
    compare: (a, b) =>
      createdOf(b) - createdOf(a) || workflowTitle(a).localeCompare(workflowTitle(b)),
  },
  {
    id: 'next',
    label: 'Next run',
    compare: (a, b) =>
      (a.next_run_at ?? 'z').localeCompare(b.next_run_at ?? 'z') ||
      workflowTitle(a).localeCompare(workflowTitle(b)),
  },
]

export function ownerColumnShown(rows: readonly WorkflowListItem[], viewer: Viewer): boolean {
  return rows.some((row) => row.owner_user_id !== viewer.id)
}

export function LastRun({ row, stacked = false }: { row: WorkflowListItem; stacked?: boolean }) {
  const run = row.last_run
  const waitingIds = useWaitingRunIds()
  if (!run) return <span className={QUIET}>{row.active_version ? "Hasn't run yet" : '—'}</span>
  const open = !run.finished_at
  const mark =
    open && waitingIds.has(run.id)
      ? { tone: 'needs-you' as const, label: STATUS_WORDS['needs-you'] }
      : runMark({ state: run.status, cancel_requested_at: null })
  const at = open ? (run.started_at ?? null) : run.finished_at
  const marked = MARKED_TONES.has(mark.tone)
  if (stacked)
    return (
      <span className="tw:inline-flex tw:max-w-full tw:min-w-0 tw:flex-col tw:items-start">
        {marked ? <StatusMark tone={mark.tone} label={mark.label} /> : null}
        {run.status === 'rejected' ? (
          <span className="tw:block tw:max-w-full tw:truncate" title={rejectedWord(run.reason)}>
            {rejectedWord(run.reason)}
          </span>
        ) : null}
        {at ? <Timestamp value={at} /> : null}
      </span>
    )
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-1">
      {marked ? (
        <>
          <StatusMark tone={mark.tone} label={mark.label} />
          {run.status === 'rejected' ? <span>{rejectedWord(run.reason)}</span> : null}
          {at ? <span>·</span> : null}
        </>
      ) : null}
      {at ? <Timestamp value={at} /> : null}
    </span>
  )
}

export const STARTS_WORDS: Record<NonNullable<WorkflowListItem['trigger_kind']>, string> = {
  schedule: 'On a schedule',
  manual: 'When someone runs it',
  form: 'When someone submits the form',
  event: 'When an event arrives',
  webhook: 'When its webhook is called',
}

export function startsWord(row: WorkflowListItem): string | null {
  return row.active_version ? STARTS_WORDS[row.trigger_kind ?? 'manual'] : null
}

export function NextRun({ row }: { row: WorkflowListItem }) {
  if (row.paused_reason || !row.active_version) return <span className={QUIET}>—</span>
  if (row.next_run_at) return <span>{whenShort(row.next_run_at)}</span>
  if (row.trigger_kind === 'schedule') return <span className={QUIET}>—</span>
  return <span>{startsWord(row)}</span>
}

export const ownerFacet = (viewer: Viewer): Facet<WorkflowListItem> => ({
  key: 'owner',
  label: 'Owner',
  values: (row) => [ownerOf(row, viewer)],
})

export const ownerColumns =
  (viewer: Viewer) =>
  (rows: readonly WorkflowListItem[]): Column<WorkflowListItem>[] =>
    ownerColumnShown(rows, viewer)
      ? [{ id: 'owner', header: 'Owner', cell: (row) => ownerOf(row, viewer) }]
      : []

export function workflowColumns(): Column<WorkflowListItem>[] {
  return [
    {
      id: 'workflow',
      header: 'Workflow',
      cell: (row) => {
        const state = listState(row)
        const title = workflowTitle(row)
        return (
          <TitleCell
            href={workflowHref(row)}
            title={state.kind === 'draft' ? <span className={QUIET}>{title}</span> : title}
            badge={
              state.kind === 'paused' ? (
                <StatusMark {...state} quiet />
              ) : row.agent_stopped && state.kind === 'active' ? (
                <StatusMark tone={state.tone} label={state.label} quiet />
              ) : undefined
            }
          />
        )
      },
    },
    { id: 'last-run', header: 'Last run', cell: (row) => <LastRun row={row} /> },
    { id: 'next-run', header: 'Next run', cell: (row) => <NextRun row={row} /> },
  ]
}
