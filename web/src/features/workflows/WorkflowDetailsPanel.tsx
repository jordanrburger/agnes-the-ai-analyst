import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, type CSSProperties, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  IconButton,
  SidePanel,
  StateView,
  STATUS_WORDS,
  StatusMark,
  Timestamp,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { ProseInline } from '../../patterns/ProseView'
import { workflowsApi } from './api'
import { LastRun, NextRun, ownerOf, workflowTitle } from './columns'
import { ALL_OF, RUNS_KEY } from './keys'
import { rowAbilities, startsText, stepLabel, workflowMenu, type RowActions } from './listCards'
import { workflowPage, workflowRunHref, workflowRunsHref } from './paths'
import { stepTitles, workflowState } from './present'
import { useServiceAppNames } from './ServiceJobPicker'
import { isOpen, rejectedWord, runMark } from './runs'
import { useWaitingRunIds } from './waitingRuns'
import type { Definition, Viewer, WorkflowListItem, WorkflowRun } from './types'

const RECENT_RUNS = 5

function Property({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <span className="tw:text-sm tw:text-muted-foreground">{label}</span>
      <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:text-sm">{children}</span>
    </>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="tw:flex tw:flex-col tw:gap-3">
      <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function goalOf(definition: unknown): string | null {
  if (typeof definition !== 'object' || definition === null) return null
  const goal = (definition as { goal?: unknown }).goal
  return typeof goal === 'string' && goal.trim() !== '' ? goal.trim() : null
}

function descriptionOf(definition: unknown): string | null {
  if (typeof definition !== 'object' || definition === null) return null
  const description = (definition as { description?: unknown }).description
  return typeof description === 'string' && description.trim() !== '' ? description.trim() : null
}

function versionText(row: WorkflowListItem): string {
  const saved = pluralize(row.latest_version ?? 0, 'version')
  return row.active_version
    ? `Version ${row.active_version} active · ${saved} saved`
    : `${saved} saved, none active`
}

const FACT_GRID: CSSProperties = { gridTemplateColumns: '120px minmax(0, 1fr)' }
export function WorkflowDetailsPanel({
  api,
  row,
  actions,
  onClose,
}: {
  api: ApiClient
  row: WorkflowListItem | null
  actions: RowActions
  onClose: () => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = row?.artifact_id ?? ''
  const show = useQuery({
    queryKey: [...ALL_OF(id), 'panel'],
    enabled: row !== null,
    queryFn: () => client.show(id),
  })
  const runs = useQuery({
    queryKey: [...RUNS_KEY(id), 'panel'],
    enabled: row !== null && Boolean(row.last_run),
    retry: false,
    queryFn: () => client.recentRuns(id, RECENT_RUNS),
  })
  const appNames = useServiceAppNames(client, row?.instance === true)
  const titles = useMemo(
    () => stepTitles(show.data?.version?.definition as Definition | undefined, appNames),
    [show.data, appNames],
  )
  const can = row ? rowAbilities(row, actions.viewer) : null
  const busy = actions.busy ? 'Another action is still running.' : undefined
  const operate = (label: string, word: string, onClick: () => void) => (
    <IconButton
      variant="secondary"
      label={label}
      disabled={actions.busy}
      disabledReason={busy}
      onClick={onClick}
    >
      {word}
    </IconButton>
  )
  const buttons =
    row && can ? (
      <>
        {can.run
          ? operate(`Run ${workflowTitle(row)} now`, 'Run now', () => actions.onRun(row))
          : null}
        {can.pause
          ? operate(`Pause ${workflowTitle(row)}`, 'Pause', () => actions.onPause(row))
          : null}
        {can.resume
          ? operate(`Resume ${workflowTitle(row)}`, 'Resume', () => actions.onResume(row))
          : null}
      </>
    ) : undefined
  const operated = new Set(['Run now', 'Pause', 'Resume'])
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(next) => !next && onClose()}
      title={row ? workflowTitle(row) : 'Workflow details'}
      subtitle={goalOf(show.data?.version?.definition) ?? undefined}
      bar={
        row
          ? {
              buttons,
              menu: workflowMenu(row, { ...actions, onQuickLook: undefined }).filter(
                (item) => !operated.has(item.label),
              ),
              fullPage: {
                href: workflowPage(row.artifact_id, row.instance),
                label: 'Open the workflow page',
              },
            }
          : undefined
      }
    >
      {row ? (
        <PanelBody
          row={row}
          viewer={actions.viewer}
          description={descriptionOf(show.data?.version?.definition)}
          showFailed={show.isError}
          onRetryShow={() => void show.refetch()}
          runs={runs}
          titles={titles}
        />
      ) : null}
    </SidePanel>
  )
}

interface RunsRead {
  data?: WorkflowRun[]
  isPending: boolean
  isError: boolean
  refetch: () => unknown
}

function Retry({ onClick }: { onClick: () => void }) {
  return (
    <Button type="button" variant="secondary" size="small" onClick={onClick}>
      Try again
    </Button>
  )
}

function PanelBody({
  row,
  viewer,
  description,
  showFailed,
  onRetryShow,
  runs,
  titles,
}: {
  row: WorkflowListItem
  viewer: Viewer
  description: string | null
  showFailed: boolean
  onRetryShow: () => void
  runs: RunsRead
  titles: ReadonlyMap<string, string>
}) {
  const waitingIds = useWaitingRunIds()
  const page = workflowPage(row.artifact_id, row.instance)
  const state = workflowState(row)
  const starts = startsText(row)
  const recent = (runs.data ?? []).slice(0, RECENT_RUNS)
  return (
    <div className="tw:flex tw:flex-col tw:gap-6 tw:pb-6">
      {showFailed ? (
        <StateView
          state="failed"
          message="Couldn't load the workflow's goal."
          action={<Retry onClick={onRetryShow} />}
        />
      ) : null}
      <div className="tw:grid tw:items-center tw:gap-x-4 tw:gap-y-3" style={FACT_GRID}>
        <Property label="State">
          {state.kind === 'active' ? (
            state.label
          ) : (
            <StatusMark tone={state.tone} label={state.label} />
          )}
        </Property>
        {starts ? <Property label="Starts">{starts}</Property> : null}
        <Property label="Next run">
          <NextRun row={row} />
        </Property>
        <Property label="Last run">
          <LastRun row={row} />
        </Property>
        <Property label="Owner">{ownerOf(row, viewer)}</Property>
        {(row.spaces ?? []).length > 0 ? (
          <Property label="Spaces">
            {(row.spaces ?? []).map((space) => space.title).join(', ')}
          </Property>
        ) : null}
        <Property label="Versions">{versionText(row)}</Property>
        <Property label="Changed">
          <Timestamp value={row.updated_at} />
        </Property>
      </div>

      {description ? (
        <Section title="Description">
          <ProseInline source={description} />
        </Section>
      ) : null}

      {(row.steps ?? []).length > 0 ? (
        <Section title="Steps">
          <ol className="tw:m-0 tw:flex tw:list-decimal tw:flex-col tw:gap-2 tw:pl-5 tw:text-sm">
            {(row.steps ?? []).map((step, index) => (
              <li key={`${step.name}-${index}`}>{titles.get(step.name) ?? stepLabel(step)}</li>
            ))}
          </ol>
          {row.step_count > (row.steps ?? []).length ? (
            <AppLink className="tw:text-sm" href={page}>
              {`${pluralize(row.step_count - (row.steps ?? []).length, 'more step')} on the diagram`}
            </AppLink>
          ) : null}
        </Section>
      ) : null}

      {row.last_run && runs.isPending ? (
        <Section title="Recent runs">
          <StateView state="loading" message="Loading recent runs…" />
        </Section>
      ) : null}
      {row.last_run && runs.isError ? (
        <Section title="Recent runs">
          <StateView
            state="failed"
            message="Couldn't load the recent runs."
            action={<Retry onClick={() => void runs.refetch()} />}
          />
        </Section>
      ) : null}
      {row.last_run && !runs.isPending && !runs.isError ? (
        <Section title="Recent runs">
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
            {recent.map((run) => {
              const mark =
                isOpen(run) && waitingIds.has(run.id)
                  ? { tone: 'needs-you' as const, label: STATUS_WORDS['needs-you'] }
                  : runMark(run)
              return (
                <li key={run.id} className="tw:flex tw:items-center tw:justify-between tw:gap-3">
                  <AppLink
                    className="tw:text-sm"
                    href={workflowRunHref(row.artifact_id, run.id, row.instance)}
                  >
                    <StatusMark tone={mark.tone} label={mark.label} />
                    {run.state === 'rejected' ? ` ${rejectedWord(run.failure_reason)}` : null}
                    {run.mode === 'test' ? ' · test run' : null}
                  </AppLink>
                  {run.started_at ? (
                    <span className="tw:text-sm tw:text-muted-foreground">
                      <Timestamp value={run.started_at} />
                    </span>
                  ) : null}
                </li>
              )
            })}
          </ul>
          <AppLink className="tw:text-sm" href={workflowRunsHref(row.artifact_id, row.instance)}>
            All runs
          </AppLink>
        </Section>
      ) : null}

      <Button asChild variant="secondary">
        <AppLink href={page}>Open workflow</AppLink>
      </Button>
    </div>
  )
}
