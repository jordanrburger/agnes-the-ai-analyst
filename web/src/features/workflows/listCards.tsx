import { ArrowRight, CalendarClock, ClipboardList, Play, Webhook, Zap } from '@keboola/design/icons'
import type { CSSProperties, ReactNode } from 'react'
import { StatusMark, type OverflowMenuItem } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { PREVIEW_RATIO } from '../artifacts-filters/ArtifactPreview'
import type { ArtifactRowData } from '../artifacts-filters/types'
import { LastRun, NextRun, STARTS_WORDS, workflowTitle } from './columns'
import { workflowPage, workflowRunsHref } from './paths'
import { WorkflowDiagramPreview } from './WorkflowDiagramPreview'
import { canResume, humanize, listState, scheduleText, workflowState } from './present'
import type { Viewer, WorkflowListItem } from './types'

type WorkflowStep = NonNullable<WorkflowListItem['steps']>[number]

const PREVIEW_FRAME: CSSProperties = { aspectRatio: PREVIEW_RATIO }

export const STARTS_ORDER = Object.values(STARTS_WORDS)

const STARTS_ICONS: Record<keyof typeof STARTS_WORDS, typeof Play> = {
  schedule: CalendarClock,
  manual: Play,
  form: ClipboardList,
  event: Zap,
  webhook: Webhook,
}

export function workflowRow(row: WorkflowListItem): ArtifactRowData {
  return {
    id: row.artifact_id,
    title: workflowTitle(row),
    content_kind: 'document',
    url: null,
    owner_user_id: row.owner_user_id ?? null,
    owner_email: row.owner_email ?? null,
    owner_name: row.owner_name ?? null,
    updated_at: row.updated_at,
    created_at: row.created_at ?? row.updated_at,
    spaces: row.spaces ?? [],
    workflow: row,
  }
}

function workflowOf(row: ArtifactRowData): WorkflowListItem {
  return row.workflow as WorkflowListItem
}

export function workflowCardStatus(row: ArtifactRowData): ReactNode {
  const state = workflowState(workflowOf(row))
  return state.kind === 'paused' ? <StatusMark tone={state.tone} label={state.label} quiet /> : null
}

export function isDraftRow(row: ArtifactRowData): boolean {
  return workflowState(workflowOf(row)).kind === 'draft'
}

export interface RowAbilities {
  run: boolean
  form: boolean
  pause: boolean
  resume: boolean
}

export function rowAbilities(row: WorkflowListItem, viewer: Pick<Viewer, 'id'>): RowAbilities {
  const state = workflowState(row)
  const owner = viewer.id !== null && row.owner_user_id === viewer.id
  const role = owner ? 'owner' : row.viewer_is_deputy ? 'deputy' : 'none'
  const live = state.kind === 'active' && !row.instance
  const startable = live && !row.needs_reactivation
  return {
    run: owner && startable && row.trigger_kind !== 'form',
    form: owner && startable && row.trigger_kind === 'form',
    pause: role !== 'none' && live,
    resume: !row.instance && canResume(state, row.paused_reason ?? null, role),
  }
}

export interface RowActions {
  viewer: Viewer
  busy: boolean
  onRun: (row: WorkflowListItem) => void
  onPause: (row: WorkflowListItem) => void
  onResume: (row: WorkflowListItem) => void
  onQuickLook?: (row: WorkflowListItem) => void
  onAddToSpace?: (row: WorkflowListItem) => void
}

export function workflowMenu(row: WorkflowListItem, actions: RowActions): OverflowMenuItem[] {
  const page = workflowPage(row.artifact_id, row.instance)
  const can = rowAbilities(row, actions.viewer)
  const operate: OverflowMenuItem[] = [
    ...(can.run
      ? [
          {
            label: 'Run now',
            description: 'Starts it now with your rights.',
            disabled: actions.busy,
            disabledReason: 'Another action is still running.',
            onSelect: () => actions.onRun(row),
          },
        ]
      : []),
    ...(can.form ? [{ label: 'Fill in the form…', href: `${page}/form` }] : []),
    ...(can.pause
      ? [
          {
            label: 'Pause',
            description: 'Nothing is dispatched until it is resumed.',
            disabled: actions.busy,
            disabledReason: 'Another action is still running.',
            onSelect: () => actions.onPause(row),
          },
        ]
      : []),
    ...(can.resume
      ? [
          {
            label: 'Resume',
            disabled: actions.busy,
            disabledReason: 'Another action is still running.',
            onSelect: () => actions.onResume(row),
          },
        ]
      : []),
  ]
  const open: OverflowMenuItem[] = [
    ...(actions.onQuickLook
      ? [{ label: 'Quick look', onSelect: () => actions.onQuickLook?.(row) }]
      : []),
    { label: 'Open runs', href: workflowRunsHref(row.artifact_id, row.instance) },
    { label: 'Version history', href: `${page}?tab=definition` },
    { label: 'Open settings', href: `${page}?tab=settings` },
    ...(actions.onAddToSpace
      ? [{ label: 'Add to space…', onSelect: () => actions.onAddToSpace?.(row) }]
      : []),
  ]
  return [
    ...operate,
    ...open.map((item, index) =>
      index === 0 && operate.length > 0 ? { ...item, separator: true } : item,
    ),
  ]
}

export function stepLabel(step: WorkflowStep): string {
  return step.title?.trim() || humanize(step.name)
}

export function startsText(row: WorkflowListItem): string | null {
  if (row.schedule) {
    const text = scheduleText(row.schedule, row.timezone ?? '')
    return `${text.charAt(0).toUpperCase()}${text.slice(1)}`
  }
  return row.active_version ? STARTS_WORDS[row.trigger_kind ?? 'manual'] : null
}

const FLOW_SHOWN = 4

export function StepFlow({ row, limit = FLOW_SHOWN }: { row: WorkflowListItem; limit?: number }) {
  const steps = (row.steps ?? []).slice(0, limit)
  if (steps.length === 0) return null
  const more = Math.max(0, row.step_count - steps.length)
  return (
    <ol
      aria-label={pluralize(row.step_count, 'step')}
      className="tw:m-0 tw:flex tw:min-w-0 tw:list-none tw:flex-wrap tw:items-center tw:gap-1 tw:p-0"
    >
      {steps.map((step, index) => (
        <li key={`${step.name}-${index}`} className="tw:flex tw:min-w-0 tw:items-center tw:gap-1">
          {index > 0 ? (
            <ArrowRight aria-hidden size={12} className="tw:shrink-0 tw:text-muted-foreground" />
          ) : null}
          <span
            className="tw:max-w-40 tw:truncate tw:rounded-md tw:bg-card tw:px-2 tw:py-0.5 tw:text-xs"
            title={stepLabel(step)}
          >
            {stepLabel(step)}
          </span>
        </li>
      ))}
      {more > 0 ? (
        <li className="tw:text-xs tw:text-muted-foreground">{`+${formatNumber(more)} more`}</li>
      ) : null}
    </ol>
  )
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
      <span className="tw:text-xs tw:text-muted-foreground">{label}</span>
      <span className="tw:min-w-0 tw:text-sm">{children}</span>
    </span>
  )
}

export function WorkflowPreview({ row }: { row: WorkflowListItem }) {
  const state = listState(row)
  const trigger = row.trigger_kind ?? (row.schedule ? 'schedule' : 'manual')
  const Icon = STARTS_ICONS[trigger]
  const starts = startsText(row)
  const scheduled = trigger === 'schedule'
  return (
    <div data-preview="" className="tw:bg-muted" style={PREVIEW_FRAME}>
      <div className="tw:flex tw:h-full tw:flex-col tw:gap-3 tw:p-4">
        <span className="tw:flex tw:min-h-5 tw:min-w-0 tw:items-center tw:gap-1.5 tw:text-xs tw:text-muted-foreground">
          <span className="tw:shrink-0">
            <StatusMark tone={state.tone} label={state.label} />
          </span>
          {starts ? (
            <>
              <span aria-hidden className="tw:shrink-0">
                ·
              </span>
              <Icon aria-hidden size={14} className="tw:shrink-0" />
              <span className="tw:min-w-0 tw:truncate" title={starts}>
                {starts}
              </span>
            </>
          ) : null}
        </span>
        <WorkflowDiagramPreview
          row={row}
          fallback={<StepFlow row={row} />}
          loading={<StepFlow row={row} limit={2} />}
        />
        <span className="tw:mt-auto tw:grid tw:grid-cols-2 tw:gap-3">
          {state.kind !== 'active' || scheduled ? (
            <Fact label="Next run">
              <NextRun row={row} />
            </Fact>
          ) : null}
          <Fact label="Last run">
            <LastRun row={row} stacked />
          </Fact>
        </span>
      </div>
    </div>
  )
}
